use crate::abi::{Erc20, UniswapV2Factory, UniswapV2Pair, UniswapV3Factory, UniswapV3Pool};
use alloy_primitives::{Address, B256, address};
use alloy_sol_types::SolEvent;
use artemis_core::types::{EventLog, NewBlock, Receipt};
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Pool {
    pub address: Address,
    pub token0: Address,
    pub token1: Address,
    /// V3 pool fee in millionths. Absent for V2 pairs.
    pub fee: Option<u32>,
}

/// Amounts are exact decimal strings in the tokens' smallest units.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum Event {
    Transfer {
        from: Address,
        to: Address,
        value: String,
    },
    /// Historical Transfer layout. The third word can be an identifier or an amount.
    UnindexedTransfer {
        from: Address,
        to: Address,
        value_or_id: String,
    },
    SwapV2 {
        sender: Address,
        to: Address,
        amount0_in: String,
        amount1_in: String,
        amount0_out: String,
        amount1_out: String,
    },
    SwapV3 {
        sender: Address,
        recipient: Address,
        amount0: String,
        amount1: String,
    },
    PoolCreated(Pool),
    Malformed,
    Unknown,
}

fn decode<E: SolEvent>(
    log: &EventLog,
    topics: usize,
    words: usize,
    map: impl FnOnce(E) -> Event,
) -> Event {
    if log.topics.len() != topics || log.data.len() != words * 32 {
        return Event::Malformed;
    }
    E::decode_raw_log_validate(log.topics.iter().copied(), &log.data)
        .map(map)
        .unwrap_or(Event::Malformed)
}

pub fn decode_event(log: &EventLog) -> Event {
    let Some(&topic) = log.topics.first() else {
        return Event::Unknown;
    };
    match topic {
        // ERC-721 shares this signature but has a third indexed field.
        Erc20::Transfer::SIGNATURE_HASH if log.topics.len() == 4 && log.data.is_empty() => {
            Event::Unknown
        }
        Erc20::Transfer::SIGNATURE_HASH if log.topics.len() == 1 && log.data.len() == 96 => {
            decode::<crate::abi::Transfer>(log, 1, 3, |e| Event::UnindexedTransfer {
                from: e.from,
                to: e.to,
                value_or_id: e.valueOrId.to_string(),
            })
        }
        Erc20::Transfer::SIGNATURE_HASH => {
            decode::<Erc20::Transfer>(log, 3, 1, |e| Event::Transfer {
                from: e.from,
                to: e.to,
                value: e.value.to_string(),
            })
        }
        UniswapV2Pair::Swap::SIGNATURE_HASH => {
            decode::<UniswapV2Pair::Swap>(log, 3, 4, |e| Event::SwapV2 {
                sender: e.sender,
                to: e.to,
                amount0_in: e.amount0In.to_string(),
                amount1_in: e.amount1In.to_string(),
                amount0_out: e.amount0Out.to_string(),
                amount1_out: e.amount1Out.to_string(),
            })
        }
        UniswapV3Pool::Swap::SIGNATURE_HASH => {
            decode::<UniswapV3Pool::Swap>(log, 3, 5, |e| Event::SwapV3 {
                sender: e.sender,
                recipient: e.recipient,
                amount0: e.amount0.to_string(),
                amount1: e.amount1.to_string(),
            })
        }
        UniswapV2Factory::PairCreated::SIGNATURE_HASH
            if log.address == address!("5c69bee701ef814a2b6a3edd4b1652cb9cc5aa6f") =>
        {
            decode::<UniswapV2Factory::PairCreated>(log, 3, 2, |e| {
                Event::PoolCreated(Pool {
                    token0: e.token0,
                    token1: e.token1,
                    address: e.pair,
                    fee: None,
                })
            })
        }
        UniswapV3Factory::PoolCreated::SIGNATURE_HASH
            if log.address == address!("1f98431c8ad98523631ae4a59f267346ea31f984") =>
        {
            decode::<UniswapV3Factory::PoolCreated>(log, 4, 2, |e| {
                Event::PoolCreated(Pool {
                    token0: e.token0,
                    token1: e.token1,
                    address: e.pool,
                    fee: Some(e.fee.to::<u32>()),
                })
            })
        }
        _ => Event::Unknown,
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Observation {
    pub transaction: B256,
    pub log_index: u64,
    pub emitter: Address,
    pub decoded: Event,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Report {
    pub block: NewBlock,
    pub transactions: usize,
    pub failed_transactions: Vec<B256>,
    pub unknown_logs: usize,
    pub events: Vec<Observation>,
}

impl Report {
    pub fn from_receipts(block: NewBlock, receipts: &[Receipt]) -> Self {
        let mut report = Self {
            block,
            transactions: receipts.len(),
            failed_transactions: vec![],
            unknown_logs: 0,
            events: vec![],
        };
        for receipt in receipts {
            if receipt.status == 0 {
                report.failed_transactions.push(receipt.transaction_hash);
            }
            for log in &receipt.logs {
                let decoded = decode_event(log);
                if decoded == Event::Unknown {
                    report.unknown_logs += 1;
                } else {
                    report.events.push(Observation {
                        transaction: receipt.transaction_hash,
                        log_index: log.log_index,
                        emitter: log.address,
                        decoded,
                    });
                }
            }
        }
        report
    }
}
