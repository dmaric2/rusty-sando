use alloy_sol_types::SolEvent;
use artemis_core::types::EventLog;
use strategy::abi::Erc20;

#[test]
fn golden_transfer() {
    let events: serde_json::Value =
        serde_json::from_str(include_str!("../../../../fixtures/events.json")).unwrap();
    let log: EventLog = serde_json::from_value(events["transfer"].clone()).unwrap();
    let event = Erc20::Transfer::decode_raw_log_validate(log.topics, &log.data).unwrap();
    assert_eq!(event.value.to_string(), events["expected"]["value"]);
    assert_eq!(format!("{:#x}", event.from), events["expected"]["from"]);
    assert_eq!(format!("{:#x}", event.to), events["expected"]["to"]);
}

use strategy::simulator::{Outcome, ReplayError, replay};
const TRANSFER: &[u8] = include_bytes!("../../../../fixtures/transfer.json");
const ETHER: &[u8] = include_bytes!("../../../../fixtures/ether.json");
const REVERT: &[u8] = include_bytes!("../../../../fixtures/revert.json");

#[test]
fn historical_replay_is_order_independent() {
    let corpus = [TRANSFER, ETHER, REVERT, ORDERED];
    let expected = corpus.map(|record| replay(record).unwrap());
    assert_eq!(expected[0].outcome, Outcome::Success);
    assert_eq!(expected[0].logs, 1);
    assert_eq!(expected[1].gas_used, 21_000);
    assert_eq!(expected[2].outcome, Outcome::Revert);
    for (record, report) in corpus.into_iter().zip(expected).rev() {
        assert_eq!(replay(record).unwrap(), report);
    }
}

use alloy_primitives::{Bytes, U256};
use alloy_sol_types::SolCall;
use serde_json::{Value, json};
use strategy::{
    abi::UniswapV2Router,
    managers::pool_manager::Catalog,
    types::{Event, Observation, Report, decode_event},
};

fn changed(path: &str, value: Value) -> Result<strategy::simulator::Comparison, ReplayError> {
    let mut record: Value = serde_json::from_slice(TRANSFER).unwrap();
    *record.pointer_mut(path).unwrap() = value;
    replay(&serde_json::to_vec(&record).unwrap())
}

#[test]
fn rejects_mutated_evidence_and_incomplete_context() {
    for (field, value) in [
        ("/receipt/status", "0x0"),
        ("/receipt/gasUsed", "0x1"),
        ("/receipt/logs/0/data", "0x00"),
        ("/prestate/transactionIndex", "0x0"),
        (
            "/balances/0xb50a167e255e92392c58a4ca77b8f254f52f59cd",
            "0x1",
        ),
    ] {
        assert!(
            matches!(changed(field, json!(value)), Err(ReplayError::Mismatch(_))),
            "{field}"
        );
    }
    let manifest: Value =
        serde_json::from_str(include_str!("../../../../fixtures/manifest.json")).unwrap();
    assert!(matches!(
        changed(
            "/prestate/accounts/0x690b9a9e9aa1c9db991c7721a92d351db4fac990/balance",
            manifest["parentMinerBalance"].clone()
        ),
        Err(ReplayError::Mismatch("balance"))
    ));
    assert!(matches!(
        changed("/transaction/type", json!("0x3")),
        Err(ReplayError::Unsupported)
    ));
    assert!(matches!(
        changed("/block/timestamp", json!("0x0")),
        Err(ReplayError::Unsupported)
    ));
    assert!(matches!(
        changed("/block/mixHash", Value::Null),
        Err(ReplayError::Invalid)
    ));
    assert!(matches!(
        changed(
            "/prestate/accounts/0x967da4048cd07ab37855c090aaf366e4ce1b9f48/storage",
            json!({})
        ),
        Err(ReplayError::Incomplete(_))
    ));
    assert!(matches!(
        changed("/prestate/accounts", json!({})),
        Err(ReplayError::Incomplete(_))
    ));
}

#[test]
fn amounts_are_exact_and_checked() {
    for value in [U256::ZERO, U256::MAX, U256::from(1)] {
        assert_eq!(
            serde_json::from_str::<U256>(&serde_json::to_string(&value).unwrap()).unwrap(),
            value
        );
    }
    assert!(serde_json::from_value::<U256>(json!(format!("0x1{}", "0".repeat(64)))).is_err());
    let wei = U256::from(10).pow(U256::from(18));
    assert_ne!(wei.to_string(), (wei + U256::ONE).to_string());
    assert!(u64::try_from(U256::MAX).is_err());
}

#[test]
fn golden_events_and_return_data() {
    let events: Value =
        serde_json::from_str(include_str!("../../../../fixtures/events.json")).unwrap();
    let decode = |key: &str| decode_event(&serde_json::from_value(events[key].clone()).unwrap());
    assert_eq!(decode("malformed"), Event::Malformed);
    assert_eq!(decode("unknown"), Event::Unknown);
    assert!(
        matches!(decode("v2"),Event::SwapV2 {amount1_in,..} if amount1_in==events["expected"]["amount1In"])
    );
    assert!(
        matches!(decode("v3"),Event::SwapV3 {amount0,..} if amount0==events["expected"]["amount0"])
    );
    let router: Value =
        serde_json::from_str(include_str!("../../../../fixtures/router-call.json")).unwrap();
    let input: Bytes = serde_json::from_value(router["call"]["data"].clone()).unwrap();
    let output: Bytes = serde_json::from_value(router["result"].clone()).unwrap();
    let call = UniswapV2Router::getAmountOutCall::abi_decode_validate(&input).unwrap();
    assert_eq!(call.amountIn, U256::from(100));
    assert_eq!(
        UniswapV2Router::getAmountOutCall::abi_decode_returns_validate(&output).unwrap(),
        U256::from(90)
    );
}

#[test]
fn catalog_import_is_idempotent_and_checks_the_emitter() {
    for (raw, fee) in [
        (include_str!("../../../../fixtures/factory-v2.json"), None),
        (
            include_str!("../../../../fixtures/factory-v3.json"),
            Some(3000),
        ),
    ] {
        let mut log: EventLog = serde_json::from_str(raw).unwrap();
        let event = decode_event(&log);
        assert!(matches!(&event,Event::PoolCreated(p) if p.fee == fee));
        let report = Report {
            block: serde_json::from_value(json!({"number":format!("{:#x}",log.block_number),
                "hash":log.block_hash,"parentHash":alloy_primitives::B256::ZERO,"timestamp":"0x1"}))
            .unwrap(),
            failed_transactions: vec![],
            transactions: 1,
            unknown_logs: 0,
            events: vec![Observation {
                transaction: log.transaction_hash,
                log_index: log.log_index,
                emitter: log.address,
                decoded: event,
            }],
        };
        let single = Catalog::rebuild(1, [&report]);
        assert_eq!(single.records.len(), 1);
        assert_eq!(single, Catalog::rebuild(1, [&report, &report]));
        log.address = alloy_primitives::Address::ZERO;
        assert_eq!(decode_event(&log), Event::Unknown);
    }
}

const ORDERED: &[u8] = include_bytes!("../../../../fixtures/ordered.json");

#[test]
fn log_order_is_significant() {
    assert_eq!(replay(ORDERED).unwrap().logs, 3);
    let mut record: Value = serde_json::from_slice(ORDERED).unwrap();
    record["receipt"]["logs"].as_array_mut().unwrap().swap(0, 1);
    assert!(matches!(
        replay(&serde_json::to_vec(&record).unwrap()),
        Err(ReplayError::Mismatch("ordered logs"))
    ));
}

#[test]
fn historical_transfer_without_indexed_fields() {
    let log: EventLog =
        serde_json::from_str(include_str!("../../../../fixtures/unindexed.json")).unwrap();
    assert!(
        matches!(decode_event(&log),Event::UnindexedTransfer{value_or_id,..} if value_or_id==0xc891c_u64.to_string())
    );
}
