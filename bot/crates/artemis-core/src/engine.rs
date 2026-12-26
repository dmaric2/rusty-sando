//! Wakeups are hints. Only an HTTP reconciliation can mark the consumer current.
use alloy_provider::{Provider, ProviderBuilder, WsConnect};
use serde_json::Value;
use std::{future::Future, time::Duration};
use thiserror::Error;
use tokio::{
    sync::broadcast::{self, error::RecvError},
    task::JoinSet,
    time::{MissedTickBehavior, interval, timeout},
};
use url::Url;

#[derive(Debug, Error, PartialEq, Eq)]
pub enum EngineError {
    #[error("HEADS_URL connection or subscription failed")]
    Subscribe,
    #[error("collector or channel stopped unexpectedly")]
    Closed,
    #[error("worker shutdown deadline exceeded")]
    Shutdown,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Wake {
    Poll,
    Gap,
}

pub type Queue = broadcast::Receiver<Wake>;

pub async fn receive(queue: &mut Queue) -> Result<Wake, EngineError> {
    match queue.recv().await {
        Ok(wake) => Ok(wake),
        Err(RecvError::Lagged(_)) => Ok(Wake::Gap),
        Err(RecvError::Closed) => Err(EngineError::Closed),
    }
}

pub async fn collect(
    sender: broadcast::Sender<Wake>,
    heads: Option<Url>,
    period: Duration,
    deadline: Duration,
) -> Result<(), EngineError> {
    let mut timer = interval(period);
    timer.set_missed_tick_behavior(MissedTickBehavior::Skip);
    if let Some(url) = heads {
        let connection = WsConnect::new(url.as_str()).with_max_retries(2);
        let provider = timeout(
            deadline,
            ProviderBuilder::new()
                .disable_recommended_fillers()
                .connect_ws(connection),
        )
        .await
        .map_err(|_| EngineError::Subscribe)?
        .map_err(|_| EngineError::Subscribe)?;
        let mut subscription = timeout(
            deadline,
            provider
                .subscribe::<_, Value>(("newHeads",))
                .channel_size(8),
        )
        .await
        .map_err(|_| EngineError::Subscribe)?
        .map_err(|_| EngineError::Subscribe)?;
        loop {
            let wake = tokio::select! {
                _ = timer.tick() => Wake::Poll,
                result = subscription.recv() => match result {
                    Ok(_) => Wake::Poll,
                    Err(RecvError::Lagged(_)) => Wake::Gap,
                    Err(RecvError::Closed) => return Err(EngineError::Closed),
                }
            };
            sender.send(wake).map_err(|_| EngineError::Closed)?;
        }
    }
    loop {
        timer.tick().await;
        sender.send(Wake::Poll).map_err(|_| EngineError::Closed)?;
    }
}

/// Keep the consumer in this task. Dropping its future cancels in-flight reads. The
/// collector is owned by a JoinSet and must terminate within the shutdown deadline.
pub async fn supervise<E: From<EngineError>>(
    collector: impl Future<Output = Result<(), EngineError>> + Send + 'static,
    consumer: impl Future<Output = Result<(), E>>,
    shutdown: impl Future<Output = Result<(), E>>,
) -> Result<(), E> {
    let mut workers = JoinSet::new();
    workers.spawn(collector);
    let result = tokio::select! {
        biased;
        worker = workers.join_next() => Err(match worker {
            Some(Ok(Err(e))) => e,
            _ => EngineError::Closed,
        }.into()),
        result = consumer => result,
        result = shutdown => result,
    };
    timeout(Duration::from_secs(5), workers.shutdown())
        .await
        .map_err(|_| EngineError::Shutdown)?;
    result
}
