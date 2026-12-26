#!/usr/bin/env python3
"""Exercise the actual CLI against a loopback-only, recording JSON-RPC server."""
from collections import Counter
import http.server
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(sys.argv[1]).resolve()
TRANSFER = json.loads((ROOT / "fixtures/transfer.json").read_text())
ALLOWED = {"eth_chainId", "eth_getBlockByNumber", "eth_getLogs", "eth_getBlockReceipts"}
TOKEN = "SYNTHETIC_credential_DO_NOT_LOG"
NOW = int(time.time())


def word(n):
    return f"0x{n:064x}"


class Chain:
    safe = 3
    finalized = 1
    branch = 0
    conflict = False
    stale = False
    fault = None
    requests = Counter()
    errors = []

    def block_hash(self, n):
        if self.conflict and n == 1:
            return word(999)
        return word(n + (self.branch * 100 if n >= 2 else 0))

    def result(self, method, args):
        if method == "eth_chainId":
            return "0x2" if self.fault == "chain" else "0x1"
        if method == "eth_getBlockByNumber":
            tag, full = args
            assert full is False
            if tag in ("safe", "finalized"):
                n = getattr(self, tag)
            else:
                n = int(tag, 16)
                assert 1 <= n <= self.safe and tag == hex(n)
            return dict(number=hex(n), hash=self.block_hash(n), parentHash=self.block_hash(n - 1),
                        timestamp=hex(NOW - (3600 if self.stale else 0)),
                        transactions=[word(1000 + n)])
        block_hash = args[0] if method == "eth_getBlockReceipts" else args[0]["blockHash"]
        n = next(n for n in range(1, self.safe + 1) if self.block_hash(n) == block_hash)
        receipt = dict(TRANSFER["receipt"], blockHash=block_hash, blockNumber=hex(n),
                       transactionHash=word(1000 + n), transactionIndex="0x0")
        log = dict(receipt["logs"][0], blockHash=block_hash, blockNumber=hex(n),
                   transactionHash=receipt["transactionHash"], transactionIndex="0x0", logIndex="0x0")
        if method == "eth_getLogs":
            return [] if self.fault == "mismatch" else [log]
        return [dict(receipt, logs=[log])]


class Server(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        chain = self.server.chain
        try:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = request["method"]
            chain.requests[method] += 1
            assert method in ALLOWED, method
            if chain.fault == "disconnect":
                return
            if chain.fault == "timeout":
                time.sleep(0.25)
                return
            if chain.fault == "rate":
                self.send_error(429)
                return
            envelope = dict(id=request["id"], jsonrpc="2.0")
            if chain.fault == "unsupported":
                envelope["error"] = dict(code=-32601, message=TOKEN)
            elif chain.fault == "null":
                envelope["result"] = None
            else:
                envelope["result"] = chain.result(method, request["params"])
            response = json.dumps(envelope).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)
        except Exception as error:
            chain.errors.append(str(error))
            self.send_error(400)


def trial(server, state):
    chain = server.chain
    env = dict(RPC_URL=f"http://127.0.0.1:{server.server_port}/{TOKEN}", DISCORD_WEBHOOK=TOKEN,
               STATE_DIR=str(state), TIMEOUT_MS="1000", RETRIES="0", POLL_SECS="1")
    snapshot = state / "reports.json"

    def run(*args, expected="", **extra):
        result = subprocess.run([BINARY, *args], env=env | extra, capture_output=True, timeout=15, text=True)
        assert not chain.errors, chain.errors
        assert TOKEN not in result.stderr + result.stdout
        assert (result.returncode != 0) == bool(expected), (result.returncode, result.stderr)
        assert expected in result.stderr, result.stderr
        return json.loads(result.stdout) if result.stdout else None

    run("pending", expected="usage")
    assert run("replay")["outcome"] == "success"
    run("monitor", "--once", RPC_URL=f"http://user:{TOKEN}@localhost", expected="RPC_URL")
    run("monitor", "--once", CHAIN_ID="0", expected="CHAIN_ID")
    run("monitor", "--once", RETRIES="9", expected="RETRIES")
    assert not chain.requests
    first = run("monitor", "--once", BATCH="1", expected="incomplete")
    assert first["tip"]["number"] == "0x1"
    original = snapshot.read_bytes()
    for fault, expected in [("chain", "wrong CHAIN_ID"), ("null", "missing RPC result"),
                            ("unsupported", "unsupported read method"), ("rate", "rate limit"),
                            ("disconnect", "unavailable"), ("timeout", "timeout"),
                            ("mismatch", "inconsistent block")]:
        chain.fault = fault
        before = chain.requests.total()
        run("monitor", "--once", expected=expected, TIMEOUT_MS="100" if fault == "timeout" else "1000",
            RETRIES="1" if fault == "rate" else "0")
        if fault == "rate":
            assert chain.requests.total() - before == 2
        assert original == snapshot.read_bytes()
    chain.fault = None
    # Fail the temporary file open and then simulate a power loss after a partial write.
    temp = state / "reports.next"
    temp.mkdir()
    run("monitor", "--once", expected="out of space")
    assert original == snapshot.read_bytes()
    temp.rmdir()
    temp.write_bytes(b'{"checksum":')
    started = time.monotonic()
    assert run("monitor", "--once")["added"] == 2
    recovery_ms = round((time.monotonic() - started) * 1000)
    assert (state / "reports.previous").read_bytes() == original
    uninterrupted = snapshot.read_bytes()
    assert run("monitor", "--once")["added"] == 0
    assert snapshot.read_bytes() == uninterrupted
    # Restore a compatible earlier snapshot, then reprocess exactly the missing suffix.
    snapshot.write_bytes(original)
    run("monitor", "--once")
    assert snapshot.read_bytes() == uninterrupted
    chain.branch = 1
    assert run("monitor", "--once")["orphaned"] == 2
    repaired = snapshot.read_bytes()
    alternate = state / "clean"
    run("monitor", "--once", STATE_DIR=str(alternate))
    assert repaired == (alternate / "reports.json").read_bytes()
    reports = json.loads(repaired)["state"]["reports"]
    keys = [(r["block"]["hash"], e["transaction"], e["log_index"]) for r in reports for e in r["events"]]
    assert len(set(keys)) == len(keys) == 3
    chain.conflict = True
    run("monitor", "--once", expected="finalized history conflict")
    assert repaired == snapshot.read_bytes()
    chain.conflict = False
    snapshot.write_bytes(b"bad")
    run("monitor", "--once", expected="corrupt snapshot")
    assert snapshot.read_bytes() == b"bad"
    snapshot.write_bytes(repaired)
    chain.stale = True
    run("monitor", "--once", expected="stale", STATE_DIR=str(state / "stale"))
    chain.stale = False
    reconnect_ms = None
    if os.name == "posix":
        # Disconnect a live, ready service, advance two heights, then restore the feed.
        live = subprocess.Popen([BINARY, "monitor"], env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        try:
            assert select.select([live.stdout], [], [], 5)[0]
            assert json.loads(live.stdout.readline())["added"] == 0
            chain.fault = "disconnect"
            before = chain.requests["eth_chainId"]
            deadline = time.monotonic() + 5
            while chain.requests["eth_chainId"] == before and time.monotonic() < deadline:
                time.sleep(0.01)
            assert chain.requests["eth_chainId"] > before
            assert snapshot.read_bytes() == repaired
            chain.safe = 5
            resume = time.monotonic()
            chain.fault = None
            assert select.select([live.stdout], [], [], 5)[0]
            assert json.loads(live.stdout.readline())["added"] == 2
            reconnect_ms = round((time.monotonic() - resume) * 1000)
            live.send_signal(signal.SIGTERM)
            _, stderr = live.communicate(timeout=6)
            assert live.returncode == 0 and TOKEN not in stderr
            assert "interval incomplete" in stderr
            heartbeats = [json.loads(line)["fields"] for line in stderr.splitlines()]
            assert any(item.get("live") and not item["ready"] and item["report_failures"] for item in heartbeats)
            assert any(item.get("ready") and item["report_failures"] for item in heartbeats)
        finally:
            if live.poll() is None:
                live.kill()
                live.wait()
        repaired = snapshot.read_bytes()
        run("monitor", "--once", STATE_DIR=str(state / "resumed"))
        assert repaired == (state / "resumed/reports.json").read_bytes()
        chain.fault = "timeout"
        daemon = subprocess.Popen([BINARY, "monitor"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            time.sleep(0.1)
            daemon.send_signal(signal.SIGTERM)
            _, stderr = daemon.communicate(timeout=6)
            assert daemon.returncode == 0 and TOKEN.encode() not in stderr
            assert snapshot.read_bytes() == repaired
        finally:
            if daemon.poll() is None:
                daemon.kill()
                daemon.wait()
    assert not chain.errors and set(chain.requests) == ALLOWED
    print(json.dumps(dict(reads=chain.requests, recovery_ms=recovery_ms, reconnect_ms=reconnect_ms, duplicates=0, orphaned=2,
                          unexpected_methods=0, snapshot_bytes=len(repaired))))


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Enable Python assertions for the trial")
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server) as server, tempfile.TemporaryDirectory() as path:
        server.chain = Chain()
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            trial(server, Path(path))
        finally:
            server.shutdown()
            worker.join()
