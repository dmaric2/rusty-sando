use crate::types::{Event, Pool, Report};
use alloy_primitives::{Address, B256};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct PoolRecord {
    pub chain_id: u64,
    pub number: u64,
    pub hash: B256,
    pub pool: Pool,
}

/// A bounded index over the retained, verified reports. Rebuildable after any rollback.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Catalog {
    pub schema: u32,
    pub records: BTreeMap<Address, PoolRecord>,
}

impl Catalog {
    pub fn rebuild<'a>(chain_id: u64, reports: impl IntoIterator<Item = &'a Report>) -> Self {
        let mut records = BTreeMap::new();
        for report in reports {
            for event in &report.events {
                if let Event::PoolCreated(pool) = &event.decoded {
                    records.entry(pool.address).or_insert_with(|| PoolRecord {
                        chain_id,
                        number: report.block.number,
                        hash: report.block.hash,
                        pool: pool.clone(),
                    });
                }
            }
        }
        Self { schema: 1, records }
    }
}
