//! Schema 1 uses the exact prestate at a transaction index. Never query a node during execution.
mod database;

use alloy_primitives::{Address, B256, Bytes, TxKind, U256};
use artemis_core::types::{NewBlock, Receipt, quantity};
use database::Prestate;
use revm::{
    Context, ExecuteEvm, MainBuilder, MainContext,
    context::{BlockEnv, TxEnv},
    context_interface::result::{EVMError, ExecutionResult},
    primitives::hardfork::SpecId,
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum ReplayError {
    #[error("incomplete or malformed replay record")]
    Invalid,
    #[error("unsupported chain, fork, schema or transaction type")]
    Unsupported,
    #[error("incomplete prestate: {0}")]
    Incomplete(#[from] database::Missing),
    #[error("recorded transaction failed validation")]
    Execution,
    #[error("reference mismatch in {0}")]
    Mismatch(&'static str),
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Header {
    #[serde(flatten)]
    block: NewBlock,
    miner: Address,
    #[serde(with = "quantity")]
    gas_limit: u64,
    #[serde(with = "quantity")]
    base_fee_per_gas: u64,
    mix_hash: B256,
    difficulty: U256,
    excess_blob_gas: Option<U256>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct RecordedTx {
    hash: B256,
    block_hash: B256,
    #[serde(with = "quantity")]
    transaction_index: u64,
    #[serde(with = "quantity")]
    chain_id: u64,
    #[serde(rename = "type", with = "quantity")]
    kind: u64,
    from: Address,
    to: Option<Address>,
    #[serde(with = "quantity")]
    gas: u64,
    gas_price: U256,
    max_fee_per_gas: Option<U256>,
    max_priority_fee_per_gas: Option<U256>,
    #[serde(with = "quantity")]
    nonce: u64,
    value: U256,
    input: Bytes,
    access_list: Option<Vec<serde_json::Value>>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Fixture {
    schema: u32,
    chain_id: u64,
    block: Header,
    transaction: RecordedTx,
    prestate: Prestate,
    receipt: Receipt,
    balances: BTreeMap<Address, U256>,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    Success,
    Revert,
    Halt,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct Comparison {
    pub chain_id: u64,
    pub block: NewBlock,
    pub transaction: B256,
    pub outcome: Outcome,
    pub gas_used: u64,
    pub logs: usize,
    pub balances_wei: BTreeMap<Address, String>,
}

impl RecordedTx {
    fn environment(&self, base_fee: u64) -> Result<TxEnv, ReplayError> {
        let (price, priority) = match self.kind {
            0 if self.max_fee_per_gas.is_none()
                && self.max_priority_fee_per_gas.is_none()
                && self.access_list.is_none() =>
            {
                (self.gas_price, None)
            }
            2 if self.access_list.as_deref() == Some(&[]) => {
                let max = self.max_fee_per_gas.ok_or(ReplayError::Invalid)?;
                let tip = self.max_priority_fee_per_gas.ok_or(ReplayError::Invalid)?;
                if self.gas_price != max.min(tip.saturating_add(U256::from(base_fee))) {
                    return Err(ReplayError::Mismatch("effective gas price"));
                }
                (
                    max,
                    Some(u128::try_from(tip).map_err(|_| ReplayError::Invalid)?),
                )
            }
            _ => return Err(ReplayError::Unsupported),
        };
        Ok(TxEnv {
            tx_type: self.kind.try_into().map_err(|_| ReplayError::Unsupported)?,
            caller: self.from,
            kind: TxKind::Call(self.to.ok_or(ReplayError::Unsupported)?),
            gas_limit: self.gas,
            gas_price: price.try_into().map_err(|_| ReplayError::Invalid)?,
            gas_priority_fee: priority,
            chain_id: Some(self.chain_id),
            value: self.value,
            data: self.input.clone(),
            nonce: self.nonce,
            ..Default::default()
        })
    }
}

/// A successful comparison may describe a reverted transaction.
pub fn replay(input: &[u8]) -> Result<Comparison, ReplayError> {
    let fixture: Fixture = serde_json::from_slice(input).map_err(|_| ReplayError::Invalid)?;
    let header = fixture.block;
    let block = header.block;
    let tx = fixture.transaction;
    let state = fixture.prestate;
    let receipt = fixture.receipt;

    // Mainnet Shanghai inclusive, Cancun exclusive. Later forks require additional evidence.
    if fixture.schema != 1
        || fixture.chain_id != 1
        || tx.chain_id != 1
        || !(17_034_870..19_426_587).contains(&block.number)
        || !(1_681_338_455..1_710_338_135).contains(&block.timestamp)
        || header.excess_blob_gas.is_some()
        || !header.difficulty.is_zero()
        || header.gas_limit > 30_000_000
    {
        return Err(ReplayError::Unsupported);
    }
    if block.hash.is_zero()
        || tx.hash.is_zero()
        || tx.block_hash != block.hash
        || state.block_hash != block.hash
        || state.transaction_index != tx.transaction_index
        || !receipt.belongs_to(&block, tx.transaction_index, tx.hash)
        || !fixture.balances.contains_key(&tx.from)
        || !fixture.balances.contains_key(&header.miner)
    {
        return Err(ReplayError::Mismatch(
            "block, transaction or trace identity",
        ));
    }

    let env = BlockEnv {
        number: U256::from(block.number),
        timestamp: U256::from(block.timestamp),
        beneficiary: header.miner,
        gas_limit: header.gas_limit,
        basefee: header.base_fee_per_gas,
        prevrandao: Some(header.mix_hash),
        difficulty: header.difficulty,
        blob_excess_gas_and_price: None,
        slot_num: 0,
    };
    let mut evm = Context::mainnet()
        .with_ref_db(&state)
        .with_block(env)
        .modify_cfg_chained(|cfg| {
            cfg.chain_id = fixture.chain_id;
            cfg.set_spec_and_mainnet_gas_params(SpecId::SHANGHAI);
        })
        .build_mainnet();
    let execution = evm
        .transact(tx.environment(header.base_fee_per_gas)?)
        .map_err(|e| match e {
            EVMError::Database(err) => ReplayError::Incomplete(err),
            _ => ReplayError::Execution,
        })?;
    let result = execution.result;
    let outcome = match result {
        ExecutionResult::Success { .. } => Outcome::Success,
        ExecutionResult::Revert { .. } => Outcome::Revert,
        ExecutionResult::Halt { .. } => Outcome::Halt,
    };
    if u64::from(result.is_success()) != receipt.status {
        return Err(ReplayError::Mismatch("receipt status"));
    }
    if result.tx_gas_used() != receipt.gas_used {
        return Err(ReplayError::Mismatch("gas used"));
    }
    if receipt
        .logs
        .windows(2)
        .any(|p| p[0].log_index.checked_add(1) != Some(p[1].log_index))
        || result.logs().len() != receipt.logs.len()
        || result
            .logs()
            .iter()
            .zip(&receipt.logs)
            .any(|(actual, expected)| {
                actual.address != expected.address
                    || actual.topics() != expected.topics
                    || actual.data.data != expected.data
            })
    {
        return Err(ReplayError::Mismatch("ordered logs"));
    }
    let mut balances_wei = BTreeMap::new();
    for (address, expected) in fixture.balances {
        let actual = execution
            .state
            .get(&address)
            .ok_or(ReplayError::Mismatch("account"))?
            .info
            .balance;
        if actual != expected {
            return Err(ReplayError::Mismatch("balance"));
        }
        balances_wei.insert(address, actual.to_string());
    }
    Ok(Comparison {
        chain_id: fixture.chain_id,
        block,
        transaction: tx.hash,
        outcome,
        gas_used: result.tx_gas_used(),
        logs: result.logs().len(),
        balances_wei,
    })
}
