use std::collections::BTreeMap;

use alloy_primitives::{Address, B256, Bytes, U256};
use artemis_core::types::quantity;
use revm::{
    DatabaseRef, bytecode::Bytecode, database_interface::DBErrorMarker, state::AccountInfo,
};
use serde::Deserialize;

#[derive(Debug, thiserror::Error)]
#[error("missing recorded {0}")]
pub struct Missing(pub &'static str);
impl DBErrorMarker for Missing {}

#[derive(Deserialize)]
struct Account {
    balance: U256,
    nonce: u64,
    code: Bytes,
    storage: BTreeMap<U256, U256>,
}

/// A null account records proven absence. A missing key means the trace is incomplete.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct Prestate {
    pub block_hash: B256,
    #[serde(with = "quantity")]
    pub transaction_index: u64,
    accounts: BTreeMap<Address, Option<Account>>,
    #[serde(default)]
    ancestors: BTreeMap<u64, B256>,
}

impl DatabaseRef for Prestate {
    type Error = Missing;

    fn basic_ref(&self, address: Address) -> Result<Option<AccountInfo>, Missing> {
        let account = self.accounts.get(&address).ok_or(Missing("account"))?;
        Ok(account.as_ref().map(|a| {
            let code = Bytecode::new_legacy(a.code.clone());
            AccountInfo::new(a.balance, a.nonce, code.hash_slow(), code)
        }))
    }

    fn code_by_hash_ref(&self, hash: B256) -> Result<Bytecode, Missing> {
        self.accounts
            .values()
            .flatten()
            .map(|a| Bytecode::new_legacy(a.code.clone()))
            .find(|code| code.hash_slow() == hash)
            .ok_or(Missing("code"))
    }

    fn storage_ref(&self, address: Address, index: U256) -> Result<U256, Missing> {
        self.accounts
            .get(&address)
            .and_then(Option::as_ref)
            .and_then(|a| a.storage.get(&index))
            .copied()
            .ok_or(Missing("storage"))
    }

    fn block_hash_ref(&self, number: u64) -> Result<B256, Missing> {
        self.ancestors
            .get(&number)
            .copied()
            .ok_or(Missing("ancestor hash"))
    }
}
