//! Reports, catalog and cursor form one checksummed, atomically replaced snapshot.
use super::pool_manager::Catalog;
use crate::types::{Event, Report};
use alloy_primitives::{B256, keccak256};
use artemis_core::{
    collectors::block_collector::{Height, ReadError, Reader},
    types::NewBlock,
};
use serde::{Deserialize, Serialize};
use std::{
    collections::VecDeque,
    fs::{self, File},
    io::{self, Write},
    path::{Path, PathBuf},
};
use thiserror::Error;

const MAX_BYTES: u64 = 64 * 1024 * 1024;

#[derive(Debug, Error)]
pub enum MonitorError {
    #[error(transparent)]
    Read(#[from] ReadError),
    #[error("finalized history conflict, publication stopped")]
    Finality,
    #[error("no retained common ancestor")]
    History,
    #[error("wrong chain, incompatible or corrupt snapshot")]
    Snapshot,
    #[error("state directory unavailable, locked or out of space")]
    Storage,
    #[error("source regressed behind the finalized checkpoint")]
    Stale,
    #[error("snapshot retention or byte limit exceeded")]
    Limit,
}

impl From<io::Error> for MonitorError {
    fn from(_: io::Error) -> Self {
        Self::Storage
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Snapshot {
    pub schema: u32,
    pub chain_id: u64,
    pub finalized: NewBlock,
    pub reports: VecDeque<Report>,
    pub catalog: Catalog,
}

impl Snapshot {
    /// Even a regressed tag can contradict a retained, already finalized block.
    fn check_finalized(&self, header: &NewBlock) -> Result<(), MonitorError> {
        if header.number <= self.finalized.number
            && let Some(known) = self
                .reports
                .iter()
                .find(|r| r.block.number == header.number)
        {
            if known.block.hash != header.hash {
                return Err(MonitorError::Finality);
            }
            if known.block != *header {
                return Err(ReadError::Inconsistent.into());
            }
        }
        Ok(())
    }

    fn validate(&self, chain: u64) -> Result<(), MonitorError> {
        if self.schema != 1
            || self.chain_id != chain
            || self.reports.is_empty()
            || !self.reports.iter().any(|r| r.block == self.finalized)
            || !self
                .reports
                .iter()
                .zip(self.reports.iter().skip(1))
                .all(|(a, b)| {
                    a.block.number.checked_add(1) == Some(b.block.number)
                        && a.block.hash == b.block.parent_hash
                        && a.block.timestamp < b.block.timestamp
                })
        {
            return Err(MonitorError::Snapshot);
        }
        Ok(())
    }
}

#[derive(Serialize, Deserialize)]
struct Envelope {
    checksum: B256,
    state: Snapshot,
}

pub struct Store {
    directory: PathBuf,
    _lock: File,
    chain: u64,
    current: Option<Snapshot>,
}

impl Store {
    pub fn open(path: &Path, chain: u64) -> Result<Self, MonitorError> {
        fs::create_dir_all(path)?;
        let lock = File::options()
            .create(true)
            .append(true)
            .open(path.join("writer.lock"))?;
        lock.try_lock().map_err(|_| MonitorError::Storage)?;
        let file = path.join("reports.json");
        let current = if file.try_exists()? {
            if fs::metadata(&file)?.len() > MAX_BYTES {
                return Err(MonitorError::Limit);
            }
            let Envelope {
                checksum,
                mut state,
            } = serde_json::from_slice(&fs::read(file)?).map_err(|_| MonitorError::Snapshot)?;
            if checksum != keccak256(encode_state(&state)?) {
                return Err(MonitorError::Snapshot);
            }
            state.validate(chain)?;
            // Pool metadata is derived and can always be rebuilt from confirmed reports.
            state.catalog = Catalog::rebuild(chain, &state.reports);
            Some(state)
        } else {
            None
        };
        Ok(Self {
            directory: path.to_owned(),
            _lock: lock,
            chain,
            current,
        })
    }

    pub fn snapshot(&self) -> Option<&Snapshot> {
        self.current.as_ref()
    }

    fn commit(&mut self, state: Snapshot) -> Result<(), MonitorError> {
        state.validate(self.chain)?;
        // Write the same bytes we hashed, without serializing every report twice.
        let data = encode_state(&state)?;
        let checksum = keccak256(&data);
        let prefix = format!(r#"{{"checksum":"{checksum:#x}","state":"#);
        if (prefix.len() + data.len() + 1) as u64 > MAX_BYTES {
            return Err(MonitorError::Limit);
        }
        let temp = self.directory.join("reports.next");
        let file = self.directory.join("reports.json");
        let previous = self.directory.join("reports.previous");
        // Do not truncate a symlink or hard link left at the temporary path.
        if temp.try_exists()? {
            fs::remove_file(&temp)?;
        }
        let mut output = File::create_new(&temp)?;
        output.write_all(prefix.as_bytes())?;
        output.write_all(&data)?;
        output.write_all(b"}")?;
        output.sync_all()?;
        if file.try_exists()? {
            if previous.try_exists()? {
                fs::remove_file(&previous)?;
            }
            fs::hard_link(&file, &previous)?;
        }
        fs::rename(&temp, &file)?;
        File::open(&self.directory)?.sync_all()?;
        self.current = Some(state);
        Ok(())
    }

    /// Check the last durable anchor before invalidating any unfinalized suffix.
    pub async fn reconcile(
        &mut self,
        reader: &mut Reader,
        batch: usize,
        retention: usize,
    ) -> Result<Progress, MonitorError> {
        reader.check_chain(self.chain).await?;
        let finalized = reader.block(Height::Finalized).await?.header;
        if let Some(state) = &self.current {
            state.check_finalized(&finalized)?;
            if finalized.number < state.finalized.number {
                return Err(MonitorError::Stale);
            }
            let pinned = reader.block(Height::Number(state.finalized.number)).await?;
            state.check_finalized(&pinned.header)?;
        }
        let safe = reader.block(Height::Safe).await?.header;
        if let Some(state) = &self.current {
            state.check_finalized(&safe)?;
        }
        if safe.number < finalized.number || (safe.number == finalized.number && safe != finalized)
        {
            return Err(ReadError::Inconsistent.into());
        }
        let mut reports = VecDeque::new();
        let mut orphaned = 0;
        if let Some(state) = &self.current {
            let anchor = &state.finalized;
            let last = state.reports.back().ok_or(MonitorError::History)?;
            // A lagging provider can return an older safe tag without a reorganization.
            if last.block.number > safe.number && state.reports.iter().any(|r| r.block == safe) {
                return Err(MonitorError::Stale);
            }
            // Idle polls still pin both tags but need no copy of the retained events.
            if last.block == safe && finalized == *anchor && state.reports.len() <= retention {
                if safe != finalized
                    && reader.block(Height::Number(safe.number)).await?.header != safe
                {
                    return Err(ReadError::Inconsistent.into());
                }
                return Ok(Progress::idle(safe));
            }
            reports = state.reports.clone();
            while let Some(last) = reports.back() {
                if last.block.number <= safe.number {
                    let pinned = reader
                        .block(Height::Number(last.block.number))
                        .await?
                        .header;
                    if pinned == last.block {
                        break;
                    }
                    if pinned.hash == last.block.hash {
                        return Err(ReadError::Inconsistent.into());
                    }
                }
                if last.block.number <= anchor.number {
                    return Err(MonitorError::Finality);
                }
                reports.pop_back();
                orphaned += 1;
            }
        }

        let mut added = 0;
        let mut malformed_logs = 0;
        let mut unknown_logs = 0;
        // Every newly processed report must be visible in a committed snapshot,
        // including after lengthy downtime with a small retention window.
        for _ in 0..batch.min(retention) {
            let number = match reports.back() {
                Some(last) if last.block.number >= safe.number => break,
                Some(last) => last.block.number + 1,
                None => finalized.number,
            };
            let block = reader.block(Height::Number(number)).await?;
            if reports.back().is_some_and(|last| {
                last.block.hash != block.header.parent_hash
                    || last.block.timestamp >= block.header.timestamp
            }) || (number == finalized.number && block.header != finalized)
                || (number == safe.number && block.header != safe)
            {
                return Err(ReadError::Inconsistent.into());
            }
            let receipts = reader.receipts(&block).await?;
            let report = Report::from_receipts(block.header, &receipts);
            unknown_logs += report.unknown_logs;
            malformed_logs += report
                .events
                .iter()
                .filter(|e| e.decoded == Event::Malformed)
                .count();
            reports.push_back(report);
            added += 1;
        }
        let tip = reports.back().ok_or(MonitorError::History)?.block.clone();
        if reader.block(Height::Number(tip.number)).await?.header != tip
            || (tip.number == safe.number && tip != safe)
        {
            return Err(ReadError::Inconsistent.into());
        }
        // While catching up, only anchor the prefix already verified and saved.
        let anchor = if tip.number < finalized.number {
            tip.clone()
        } else {
            finalized
        };
        while reports.len() > retention {
            if reports
                .front()
                .is_some_and(|r| r.block.number >= anchor.number)
            {
                return Err(MonitorError::Limit);
            }
            reports.pop_front();
        }
        if added > 0
            || orphaned > 0
            || self
                .current
                .as_ref()
                .is_none_or(|s| s.finalized != anchor || s.reports.len() != reports.len())
        {
            let catalog = Catalog::rebuild(self.chain, &reports);
            self.commit(Snapshot {
                schema: 1,
                chain_id: self.chain,
                reports,
                catalog,
                finalized: anchor,
            })?;
        }
        Ok(Progress {
            tip,
            safe: safe.number,
            added,
            orphaned,
            malformed_logs,
            unknown_logs,
        })
    }
}

fn encode_state(snapshot: &Snapshot) -> Result<Vec<u8>, MonitorError> {
    serde_json::to_vec(snapshot).map_err(|_| MonitorError::Snapshot)
}

#[derive(Debug, Serialize)]
pub struct Progress {
    pub tip: NewBlock,
    pub safe: u64,
    pub added: usize,
    pub orphaned: usize,
    pub malformed_logs: usize,
    pub unknown_logs: usize,
}

impl Progress {
    fn idle(tip: NewBlock) -> Self {
        Self {
            safe: tip.number,
            tip,
            added: 0,
            orphaned: 0,
            malformed_logs: 0,
            unknown_logs: 0,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    fn sample() -> Snapshot {
        let header: NewBlock =
            serde_json::from_str(include_str!("../../../../../fixtures/block.json")).unwrap();
        Snapshot {
            schema: 1,
            chain_id: 1,
            finalized: header.clone(),
            reports: VecDeque::from([Report::from_receipts(header, &[])]),
            catalog: Catalog::rebuild(1, []),
        }
    }

    #[test]
    fn one_writer_and_one_atomic_cursor() {
        let directory = tempdir().unwrap();
        let path = directory.path();
        let mut store = Store::open(path, 1).unwrap();
        let original = sample();
        store.commit(original.clone()).unwrap();
        let legacy = Envelope {
            checksum: keccak256(encode_state(&original).unwrap()),
            state: original.clone(),
        };
        assert_eq!(
            fs::read(path.join("reports.json")).unwrap(),
            serde_json::to_vec(&legacy).unwrap()
        );
        assert!(matches!(Store::open(path, 1), Err(MonitorError::Storage)));
        let mut broken = original.clone();
        broken.schema = 99;
        assert!(matches!(store.commit(broken), Err(MonitorError::Snapshot)));
        drop(store);
        fs::write(path.join("reports.next"), b"incomplete").unwrap();
        assert!(matches!(Store::open(path, 2), Err(MonitorError::Snapshot)));
        assert_eq!(Store::open(path, 1).unwrap().snapshot(), Some(&original));
        fs::write(path.join("reports.json"), b"corrupt").unwrap();
        assert!(matches!(Store::open(path, 1), Err(MonitorError::Snapshot)));
    }

    #[test]
    fn obsolete_catalog_rebuilt_from_retained_history() {
        let directory = tempdir().unwrap();
        let path = directory.path();
        let mut store = Store::open(path, 1).unwrap();
        let mut legacy = sample();
        legacy.catalog.schema = 0;
        store.commit(legacy).unwrap();
        drop(store);
        assert_eq!(Store::open(path, 1).unwrap().snapshot(), Some(&sample()));
    }
}
