use artemis_core::types::NewBlock;

#[test]
fn rejects_malformed_header() {
    let envelope: serde_json::Value =
        serde_json::from_str(include_str!("../../../../fixtures/malformed.json")).unwrap();
    assert!(serde_json::from_value::<NewBlock>(envelope["result"].clone()).is_err());
}

use artemis_core::collectors::block_collector::{Height, Reader};
use artemis_core::engine::{self, EngineError, Wake};
use std::{future::pending, time::Duration};
use tokio::sync::broadcast;

#[test]
fn quantities_and_padded_hashes_are_distinct() {
    let mut sample: serde_json::Value =
        serde_json::from_str(include_str!("../../../../fixtures/block.json")).unwrap();
    sample["hash"] = serde_json::json!(format!("0x{}1", "0".repeat(63)));
    for value in ["0x0", "0xffffffffffffffff"] {
        sample["number"] = serde_json::json!(value);
        let block: NewBlock = serde_json::from_value(sample.clone()).unwrap();
        let round_trip = serde_json::to_value(block).unwrap();
        assert_eq!(round_trip["number"], value);
        assert_eq!(round_trip["hash"], sample["hash"]);
    }
    for value in ["0x01", "0x", "0x+1", "0x10000000000000000", "1"] {
        sample["number"] = serde_json::json!(value);
        assert!(serde_json::from_value::<NewBlock>(sample.clone()).is_err());
    }
}

#[tokio::test]
async fn lag_marks_gap_and_close_exits() {
    let (sender, mut queue) = broadcast::channel(1);
    sender.send(Wake::Poll).unwrap();
    sender.send(Wake::Poll).unwrap();
    assert_eq!(engine::receive(&mut queue).await.unwrap(), Wake::Gap);
    assert_eq!(engine::receive(&mut queue).await.unwrap(), Wake::Poll);
    drop(sender);
    assert_eq!(
        engine::receive(&mut queue).await.unwrap_err(),
        EngineError::Closed
    );
}

#[tokio::test]
async fn failed_startup_dead_collector_and_cancellation() {
    for outcome in [Err(EngineError::Subscribe), Ok(())] {
        let expected = outcome
            .as_ref()
            .err()
            .map(|_| EngineError::Subscribe)
            .unwrap_or(EngineError::Closed);
        let result =
            engine::supervise::<EngineError>(async move { outcome }, pending(), pending()).await;
        assert_eq!(result, Err(expected));
    }
    let (dropped, done) = tokio::sync::oneshot::channel::<()>();
    let stalled = async move {
        let _guard = dropped;
        pending().await
    };
    let run = engine::supervise::<EngineError>(pending(), stalled, async { Ok(()) });
    tokio::time::timeout(Duration::from_secs(1), run)
        .await
        .unwrap()
        .unwrap();
    assert!(done.await.is_err());
}

#[tokio::test]
#[ignore = "scripts/anvil.sh starts a pinned local chain"]
async fn anvil_confirmed_reader() {
    let mut reader = Reader::new(
        std::env::var("ANVIL_URL").unwrap().parse().unwrap(),
        Duration::from_secs(2),
        0,
    )
    .unwrap();
    reader.begin_interval(8);
    reader.check_chain(1).await.unwrap();
    let block = reader.block(Height::Finalized).await.unwrap();
    assert_eq!(
        block.header,
        reader
            .block(Height::Number(block.header.number))
            .await
            .unwrap()
            .header
    );
    assert!(reader.receipts(&block).await.unwrap().is_empty());
}
