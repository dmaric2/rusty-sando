#!/usr/bin/env python3
"""Offline regression checks for the advisory gate and wall-time trial tools."""
from copy import deepcopy
from datetime import date
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from unittest.mock import patch

from rpc_stub import serve
from workload import Workload

SCRIPTS = Path(__file__).resolve().parent
BOT = SCRIPTS.parent / "bot"
soak = runpy.run_path(str(SCRIPTS / "check-soak.py"))
advisories = runpy.run_path(str(SCRIPTS / "check-advisories.py"))


def test_advisories():
    policy = json.loads((BOT / "advisory-review.json").read_bytes())
    # No live advisory database or Cargo downloads are needed for negative tests.
    finding = dict(advisory=dict(id="RUSTSEC-2026-0387"), package=dict(name="crypto-bigint", version="0.5.5"))
    report = dict(database={}, lockfile={}, vulnerabilities=dict(list=[finding]), warnings={})
    review = advisories["review"]
    today = date.fromisoformat(policy["reviewed_on"])
    changed = deepcopy(policy)
    changed["source_sha256"] = "0" * 64
    assert review(report, changed, today)["advisory_gate"] == "hold"
    changed = deepcopy(policy)
    changed["lockfile_sha256"] = "0" * 64
    assert review(report, changed, today)["advisory_gate"] == "hold"
    policy["maintainer_approval"] = None
    check = review(report, policy, today)
    assert not check["errors"] and check["advisory_gate"] == "hold"
    assert review(report, policy, date.fromisoformat(policy["expires"]))["errors"]
    changed = deepcopy(policy)
    changed["findings"][finding["advisory"]["id"]]["parents"] = []
    assert review(report, changed, today)["errors"]
    report["vulnerabilities"]["list"][0]["advisory"]["id"] = "unreviewed"
    assert review(report, policy, today)["errors"]


def test_monitor(binary, directory):
    chain = Workload(4, None)
    with serve(chain) as server:
        subprocess.run([sys.executable, SCRIPTS / "soak.py", binary, directory, "--seconds", "3", "--period", "1"],
                       env=dict(RPC_URL=f"http://127.0.0.1:{server.server_port}"),
                       stdout=subprocess.DEVNULL, check=True, timeout=15)
    status = json.loads((directory / "status.json").read_bytes())
    assert status["status"] == "elapsed" and status["checkpoints"] == 1 and status["intervals"] >= 2
    reader = soak["Reader"]("https://example.invalid", io.StringIO())

    def read(method, params):
        if method == "eth_getBlockReceipts":
            return chain.receipts(int(params[0], 16))
        return chain.result(method, params)

    evidence = io.StringIO()
    with patch.object(reader, "read", read):
        assert soak["verify"](directory, reader, evidence)
    # Resume with no further reads. Changing the stored evidence must be detected.
    with patch.object(reader, "read", side_effect=AssertionError):
        assert soak["verify"](directory, reader, evidence)
    checks = list(map(json.loads, evidence.getvalue().splitlines()))
    assert len(checks) == 4
    checks[0]["sha256"] = "0" * 64
    try:
        soak["verify"](directory, reader, io.StringIO(json.dumps(checks[0]) + "\n"))
    except AssertionError:
        pass
    else:
        raise AssertionError("incorrect report digest accepted")
    with patch.object(reader, "read", return_value=[]):
        assert not soak["verify"](directory, reader, io.StringIO())
    assert json.loads((directory / "verification.json").read_bytes())["mismatches"] == 4


def test_fallback():
    ledger = io.StringIO()
    providers = ("https://first.invalid", "https://second.invalid")
    reader = soak["Reader"](providers[0], ledger, providers[1])
    reply = b'{"jsonrpc":"2.0","id":1,"result":[]}'
    with patch.object(reader.client, "open", side_effect=[OSError(), io.BytesIO(reply)]), \
            patch("time.sleep"):
        assert reader.read("eth_getBlockReceipts", ["0x1"]) == []
    assert reader.by_host == {"first.invalid": 1, "second.invalid": 1}
    resumed = soak["Reader"](providers[0], ledger, providers[1])
    assert resumed.retries == 1 and resumed.calls.total() == 2
    wrong = b'{"jsonrpc":"2.0","id":1,"result":[{"transactionHash":"0xa","blockHash":"0xb","logs":[]}]}'
    with patch.object(resumed.client, "open", return_value=io.BytesIO(wrong)) as send:
        try:
            resumed.compare({"block": {"number": "0x1", "hash": "wrong"}}, False)
        except AssertionError:
            pass
        else:
            raise AssertionError("incorrect reference data accepted")
    assert send.call_count == 1 and resumed.by_host["second.invalid"] == 1


if __name__ == "__main__":
    if not __debug__ or Path.cwd() != BOT:
        sys.exit("Run in bot/ with Python assertions enabled")
    test_advisories()
    test_fallback()
    with tempfile.TemporaryDirectory() as parent:
        test_monitor(Path(sys.argv[1]).resolve(), Path(parent) / "trial")
    print("Advisory changes, expiry, checkpoint capture, resume and independent comparison passed")
