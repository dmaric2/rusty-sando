use alloy_primitives::{Address, B256, Bytes};
use serde::{Deserialize, Serialize};

/// JSON-RPC quantities use minimal hexadecimal encoding. Hashes retain their padding.
pub mod quantity {
    use serde::{Deserialize, Deserializer, Serializer, de::Error};

    pub fn serialize<S: Serializer>(value: &u64, s: S) -> Result<S::Ok, S::Error> {
        s.serialize_str(&format!("{value:#x}"))
    }

    pub fn deserialize<'de, D: Deserializer<'de>>(d: D) -> Result<u64, D::Error> {
        let text = String::deserialize(d)?;
        let hex = text
            .strip_prefix("0x")
            .ok_or_else(|| D::Error::custom("quantity prefix"))?;
        if hex.len() > 1 && hex.starts_with('0') || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
            return Err(D::Error::custom("noncanonical quantity"));
        }
        u64::from_str_radix(hex, 16).map_err(|_| D::Error::custom("invalid quantity"))
    }
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct NewBlock {
    #[serde(with = "quantity")]
    pub number: u64,
    pub hash: B256,
    pub parent_hash: B256,
    /// Unix seconds.
    #[serde(with = "quantity")]
    pub timestamp: u64,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct EventLog {
    pub address: Address,
    pub topics: Vec<B256>,
    pub data: Bytes,
    pub block_hash: B256,
    #[serde(with = "quantity")]
    pub block_number: u64,
    pub transaction_hash: B256,
    #[serde(with = "quantity")]
    pub transaction_index: u64,
    #[serde(with = "quantity")]
    pub log_index: u64,
    pub removed: bool,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct Receipt {
    pub block_hash: B256,
    #[serde(with = "quantity")]
    pub block_number: u64,
    pub transaction_hash: B256,
    #[serde(with = "quantity")]
    pub transaction_index: u64,
    #[serde(with = "quantity")]
    pub gas_used: u64,
    #[serde(with = "quantity")]
    pub status: u64,
    pub logs: Vec<EventLog>,
}

impl Receipt {
    pub fn belongs_to(&self, block: &NewBlock, index: u64, hash: B256) -> bool {
        self.block_hash == block.hash
            && self.block_number == block.number
            && self.transaction_hash == hash
            && self.transaction_index == index
            && self.status <= 1
            && (self.status == 1 || self.logs.is_empty())
            && self.logs.iter().all(|log| {
                !log.removed
                    && log.block_hash == block.hash
                    && log.block_number == block.number
                    && log.transaction_hash == hash
                    && log.transaction_index == index
                    && log.topics.len() <= 4
            })
    }
}
