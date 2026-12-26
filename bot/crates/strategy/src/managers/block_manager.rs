//! Reports, catalog and cursor form one checksummed, atomically replaced snapshot.
use super::pool_manager::Catalog;
use crate::types::Report;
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
            if checksum != digest(&state)? {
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
        let envelope = Envelope {
            checksum: digest(&state)?,
            state,
        };
        let data = serde_json::to_vec(&envelope).map_err(|_| MonitorError::Snapshot)?;
        if data.len() as u64 > MAX_BYTES {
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
        output.write_all(&data)?;
        output.sync_all()?;
        if file.try_exists()? {
            if previous.try_exists()? {
                fs::remove_file(&previous)?;
            }
            fs::hard_link(&file, &previous)?;
        }
        fs::rename(&temp, &file)?;
        File::open(&self.directory)?.sync_all()?;
        self.current = Some(envelope.state);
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
        let safe = reader.block(Height::Safe).await?.header;
        if safe.number < finalized.number
            || (safe.number == finalized.number && safe.hash != finalized.hash)
        {
            return Err(ReadError::Inconsistent.into());
        }
        let mut reports = VecDeque::new();
        let mut orphaned = 0;
        if let Some(state) = &self.current {
            let anchor = &state.finalized;
            if finalized.number < anchor.number {
                return Err(MonitorError::Stale);
            }
            if (finalized.number == anchor.number && finalized.hash != anchor.hash)
                || reader
                    .block(Height::Number(anchor.number))
                    .await?
                    .header
                    .hash
                    != anchor.hash
            {
                return Err(MonitorError::Finality);
            }
            // A lagging provider can return an older safe tag without a reorganization.
            if state
                .reports
                .back()
                .is_some_and(|r| r.block.number > safe.number)
                && state.reports.iter().any(|r| r.block == safe)
            {
                return Err(MonitorError::Stale);
            }
            reports = state.reports.clone();
            while let Some(last) = reports.back() {
                if last.block.number <= safe.number
                    && reader
                        .block(Height::Number(last.block.number))
                        .await?
                        .header
                        .hash
                        == last.block.hash
                {
                    break;
                }
                if last.block.number <= anchor.number {
                    return Err(MonitorError::Finality);
                }
                reports.pop_back();
                orphaned += 1;
            }
        }

        let mut added = 0;
        for _ in 0..batch {
            let number = match reports.back() {
                Some(last) if last.block.number >= safe.number => break,
                Some(last) => last.block.number + 1,
                None => finalized.number,
            };
            let block = reader.block(Height::Number(number)).await?;
            if reports
                .back()
                .is_some_and(|last| last.block.hash != block.header.parent_hash)
                || (number == finalized.number && block.header.hash != finalized.hash)
                || (number == safe.number && block.header.hash != safe.hash)
            {
                return Err(ReadError::Inconsistent.into());
            }
            let receipts = reader.receipts(&block).await?;
            reports.push_back(Report::from_receipts(block.header, &receipts));
            added += 1;
        }
        let tip = reports.back().ok_or(MonitorError::History)?.block.clone();
        if reader.block(Height::Number(tip.number)).await?.header.hash != tip.hash
            || (tip.number == safe.number && tip.hash != safe.hash)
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
        })
    }
}

fn digest(snapshot: &Snapshot) -> Result<B256, MonitorError> {
    Ok(keccak256(
        serde_json::to_vec(snapshot).map_err(|_| MonitorError::Snapshot)?,
    ))
}

#[derive(Debug, Serialize)]
pub struct Progress {
    pub tip: NewBlock,
    pub safe: u64,
    pub added: usize,
    pub orphaned: usize,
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
