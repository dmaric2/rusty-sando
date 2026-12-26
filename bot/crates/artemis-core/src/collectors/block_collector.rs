use crate::types::{EventLog, NewBlock, Receipt, quantity};
use alloy_primitives::B256;
use alloy_provider::{Provider, ProviderBuilder, RootProvider};
use alloy_transport::TransportError;
use serde::{Deserialize, de::DeserializeOwned};
use serde_json::{Value, json};
use std::{collections::HashSet, time::Duration};
use thiserror::Error;
use tokio::time::{sleep, timeout};
use url::Url;

#[derive(Debug, Error, PartialEq, Eq)]
pub enum ReadError {
    #[error("RPC client initialization failed")]
    Client,
    #[error("RPC returned the wrong CHAIN_ID")]
    Chain,
    #[error("unsupported read method")]
    Unsupported,
    #[error("missing RPC result")]
    Null,
    #[error("malformed RPC result")]
    Malformed,
    #[error("RPC timeout")]
    Timeout,
    #[error("RPC rate limit")]
    RateLimit,
    #[error("RPC unavailable")]
    Unavailable,
    #[error("inconsistent block, receipt or log data")]
    Inconsistent,
    #[error("RPC interval budget exhausted")]
    Budget,
}

impl ReadError {
    pub fn transient(&self) -> bool {
        matches!(
            self,
            Self::Timeout | Self::RateLimit | Self::Unavailable | Self::Null | Self::Inconsistent
        )
    }
}

fn classify(error: TransportError) -> ReadError {
    match error {
        TransportError::ErrorResp(e) if e.code == -32601 => ReadError::Unsupported,
        TransportError::ErrorResp(e) if matches!(e.code, -32005 | 429) => ReadError::RateLimit,
        TransportError::Transport(e) if e.as_http_error().is_some_and(|e| e.status == 429) => {
            ReadError::RateLimit
        }
        TransportError::NullResp => ReadError::Null,
        TransportError::DeserError { .. } => ReadError::Malformed,
        _ => ReadError::Unavailable,
    }
}

#[derive(Clone, Copy)]
pub enum Height {
    Safe,
    Finalized,
    Number(u64),
}

#[derive(Debug, Deserialize)]
pub struct Block {
    #[serde(flatten)]
    pub header: NewBlock,
    pub transactions: Vec<B256>,
}

#[derive(Debug, Deserialize)]
struct ChainId(#[serde(with = "quantity")] u64);

/// Only these read operations are exposed to the rest of the application.
pub struct Reader {
    provider: RootProvider,
    deadline: Duration,
    max_retries: u8,
    remaining: u32,
    pub requests: u64,
    pub retries: u64,
}

impl Reader {
    pub fn new(url: Url, deadline: Duration, max_retries: u8) -> Result<Self, ReadError> {
        let client = reqwest::Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .no_proxy()
            .retry(reqwest::retry::never())
            .build()
            .map_err(|_| ReadError::Client)?;
        let provider = ProviderBuilder::new()
            .disable_recommended_fillers()
            .connect_reqwest(client, url);
        Ok(Self {
            provider,
            deadline,
            max_retries,
            requests: 0,
            retries: 0,
            remaining: 0,
        })
    }

    pub fn begin_interval(&mut self, requests: u32) {
        self.remaining = requests;
    }

    async fn read<T: DeserializeOwned>(
        &mut self,
        method: &'static str,
        params: Value,
    ) -> Result<T, ReadError> {
        for attempt in 0..=self.max_retries {
            self.remaining = self.remaining.checked_sub(1).ok_or(ReadError::Budget)?;
            if attempt != 0 {
                self.retries += 1;
                sleep(Duration::from_millis(250 << attempt.min(5))).await;
            }
            self.requests += 1;
            let request = self
                .provider
                .raw_request::<_, Value>(method.into(), params.clone());
            let result = match timeout(self.deadline, request).await {
                Err(_) => Err(ReadError::Timeout),
                Ok(Err(err)) => Err(classify(err)),
                Ok(Ok(Value::Null)) => Err(ReadError::Null),
                Ok(Ok(value)) => serde_json::from_value(value).map_err(|_| ReadError::Malformed),
            };
            match result {
                Err(error) if error.transient() && attempt < self.max_retries => {
                    tracing::warn!(%error, method, "retrying read");
                }
                other => return other,
            }
        }
        unreachable!("inclusive attempt range")
    }

    pub async fn check_chain(&mut self, expected: u64) -> Result<(), ReadError> {
        let chain: ChainId = self.read("eth_chainId", json!([])).await?;
        if chain.0 != expected {
            return Err(ReadError::Chain);
        }
        Ok(())
    }

    pub async fn block(&mut self, height: Height) -> Result<Block, ReadError> {
        let tag = match height {
            Height::Safe => "safe".to_owned(),
            Height::Finalized => "finalized".to_owned(),
            Height::Number(n) => format!("{n:#x}"),
        };
        let block: Block = self
            .read("eth_getBlockByNumber", json!([tag, false]))
            .await?;
        if matches!(height, Height::Number(n) if block.header.number != n)
            || block.header.hash.is_zero()
        {
            return Err(ReadError::Inconsistent);
        }
        Ok(block)
    }

    pub async fn receipts(&mut self, block: &Block) -> Result<Vec<Receipt>, ReadError> {
        let hash = block.header.hash;
        let receipts: Vec<Receipt> = self.read("eth_getBlockReceipts", json!([hash])).await?;
        let logs: Vec<EventLog> = self
            .read("eth_getLogs", json!([{"blockHash":hash}]))
            .await?;
        let mut seen = HashSet::new();
        if receipts.len() != block.transactions.len()
            || receipts
                .iter()
                .zip(&block.transactions)
                .zip(0_u64..)
                .any(|((r, tx), index)| {
                    !seen.insert(tx) || !r.belongs_to(&block.header, index, *tx)
                })
            || logs
                .iter()
                .zip(0_u64..)
                .any(|(l, index)| l.log_index != index)
            || receipts.iter().flat_map(|r| &r.logs).ne(&logs)
        {
            return Err(ReadError::Inconsistent);
        }
        Ok(receipts)
    }
}
