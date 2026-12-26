use serde_json::Value;
use std::{fs, process::Command};
use tempfile::tempdir;

fn cli() -> Command {
    let mut command = Command::new(env!("CARGO_BIN_EXE_rusty-sando"));
    command.env_clear();
    command
}

#[test]
fn no_credentials_or_endpoint_needed_for_replay() {
    let result = cli().arg("replay").output().unwrap();
    assert!(result.status.success());
    let report: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(report["gas_used"], 106534);
    assert_eq!(report["logs"], 1);
    assert_eq!(report["outcome"], "success");
}

#[test]
fn bad_modes_and_secrets_fail_closed() {
    let secret = "private_endpoint_marker";
    for (mode, field) in [("submit", "usage"), ("monitor", "RPC_URL")] {
        let result = cli()
            .arg(mode)
            .env("RPC_URL", format!("http://{secret}@localhost"))
            .env("DISCORD_WEBHOOK", secret)
            .output()
            .unwrap();
        assert!(!result.status.success());
        let error = String::from_utf8(result.stderr).unwrap();
        assert!(error.contains(field));
        assert!(!error.contains(secret));
        assert!(result.stdout.is_empty());
    }
}

#[test]
fn unsupported_and_missing_data_are_not_successes() {
    let temp = tempdir().unwrap();
    let path = temp.path().join("input.json");
    for (kind, counter) in [(0, "incomplete_replays"), (3, "unsupported_replays")] {
        let mut record: Value =
            serde_json::from_str(include_str!("../../../fixtures/ether.json")).unwrap();
        record["transaction"]["type"] = Value::from(format!("0x{kind:x}"));
        record["prestate"]["accounts"] = serde_json::json!({});
        fs::write(&path, record.to_string()).unwrap();
        let result = cli().arg("replay").arg(&path).output().unwrap();
        assert!(!result.status.success());
        assert!(result.stdout.is_empty());
        let diagnostic: Value = serde_json::from_slice(&result.stderr).unwrap();
        assert_eq!(diagnostic["fields"][counter], 1);
    }
}
