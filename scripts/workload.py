#!/usr/bin/env python3
"""Exercise the CLI against recorded receipts or an accelerated, rolling chain."""
import argparse
from collections import Counter, deque
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import os
import select
import subprocess
import tempfile
import time

import reference
from rpc_stub import ALLOWED, RecordingChain, serve

RETENTION = 96
BATCH = 32


def word(value):
    return f"0x{value:064x}"


class Workload(RecordingChain):
    def __init__(self, blocks, archive):
        super().__init__()
        self.archive = archive
        if archive:
            headers = [json.loads(line) for line in (archive / "headers.jsonl").read_text().splitlines()]
            assert 1 <= len(headers) <= 64
            self.first = int(headers[0]["number"], 16)
        else:
            now = int(time.time())
            self.first = 1
            headers = [dict(number=hex(n), hash=word(n), parentHash=word(n-1),
                            timestamp=hex(now - 12 * (blocks - n))) for n in range(1, blocks + 1)]
        for n, header in enumerate(headers, self.first):
            assert header["number"] == hex(n)
            if n > self.first:
                assert header["parentHash"] == headers[n - self.first - 1]["hash"]
        self.headers = {int(h["number"], 16): h for h in headers}
        self.by_hash = {h["hash"]: n for n, h in self.headers.items()}
        assert len(self.by_hash) == len(headers)
        self.last = self.first + len(headers) - 1
        self.safe = self.last if archive else min(BATCH, self.last)
        self.finalized = self.first

    @lru_cache(maxsize=3)
    def receipts(self, n):
        if self.archive:
            return json.loads((self.archive / f"{n:#x}.json").read_bytes())
        header = self.headers[n]
        locations = dict(blockNumber=hex(n), blockHash=header["hash"])
        tx = dict(**locations, transactionIndex="0x0", transactionHash=word(100000 + n*2))
        samples = [reference.EVENTS[k] for k in ("transfer", "v2", "v3", "unknown")]
        if n % 7 == 0:
            samples.append(reference.UNINDEXED)
        if n % 17 == 0:
            samples.append(reference.EVENTS["malformed"])
        for factory, period in zip(reference.FACTORIES, (101, 127)):
            if n % period == 1:
                samples.append(factory)
        logs = [dict(log, **tx, logIndex=hex(i), blockTimestamp=header["timestamp"])
                for i, log in enumerate(samples)]
        return [dict(**tx, gasUsed="0x50000", status="0x1", logs=logs),
                dict(**locations, transactionIndex="0x1", transactionHash=word(100001 + n*2),
                     gasUsed="0x5208", status="0x0", logs=[])]

    def result(self, method, args):
        if method == "eth_chainId":
            assert not args
            return "0x1"
        if method == "eth_getBlockByNumber":
            tag, full = args
            assert full is False
            n = getattr(self, tag) if tag in ("safe", "finalized") else int(tag, 16)
            assert self.first <= n <= self.safe
            return dict(self.headers[n], transactions=[tx["transactionHash"] for tx in self.receipts(n)])
        if method == "eth_getBlockReceipts":
            return self.receipts(self.by_hash[args[0]])
        assert method == "eth_getLogs" and list(args[0]) == ["blockHash"]
        return [log for tx in self.receipts(self.by_hash[args[0]["blockHash"]]) for log in tx["logs"]]


def finish(proc):
    """Measure only this monitor, even when the parent previously ran a build."""
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
        if pid:
            proc.returncode = os.waitstatus_to_exitcode(status)
            return usage.ru_maxrss
        time.sleep(0.01)
    raise TimeoutError("monitor did not exit within the shutdown deadline")


def exercise(binary, chain, state, server):
    once = bool(chain.archive)
    env = dict(RPC_URL=f"http://127.0.0.1:{server.server_port}", STATE_DIR=str(state), RETENTION=str(RETENTION),
               POLL_SECS="1", BATCH="64" if once else str(BATCH), FRESHNESS_SECS="1" if once else "1800", RETRIES="0")
    command = [binary, "monitor"] + (["--once"] if once else [])
    cursor = chain.first - 1
    window = deque(maxlen=RETENTION)
    totals, kinds = Counter(), Counter()
    digest = hashlib.sha256()
    started = time.monotonic()
    with tempfile.TemporaryFile() as logs, subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=logs) as proc:
        try:
            while cursor < chain.last:
                assert select.select([proc.stdout], [], [], 30)[0], "no progress within 30 seconds"
                line = proc.stdout.readline()
                assert line and not chain.errors, (proc.poll(), chain.errors)
                progress = json.loads(line)
                assert progress["tip"] == chain.headers[chain.safe] and progress["safe"] == chain.safe
                assert progress["added"] == chain.safe - cursor and not progress["orphaned"]
                malformed = unknown = 0
                for n in range(cursor + 1, chain.safe + 1):
                    expected = reference.report(chain.headers[n], chain.receipts(n))
                    window.append(expected)
                    if once:
                        digest.update(json.dumps(expected, sort_keys=True, separators=(",", ":")).encode() + b"\n")
                    totals["transactions"] += expected["transactions"]
                    totals["failed_transactions"] += len(expected["failed_transactions"])
                    unknown += expected["unknown_logs"]
                    for event in expected["events"]:
                        kind = event["decoded"]["event"]
                        malformed += kind == "malformed"
                        kinds[kind] += 1
                assert (malformed, unknown) == (progress["malformed_logs"], progress["unknown_logs"])
                totals["unknown_logs"] += unknown
                snapshot = state / "reports.json"
                saved = json.loads(snapshot.read_bytes())["state"]
                assert saved["schema"] == saved["chain_id"] == 1
                assert saved["finalized"] == chain.headers[chain.finalized]
                assert len(saved["reports"]) == len(window)
                for report, expected in zip(saved["reports"], window):
                    assert report == expected, f"report differs at {expected['block']['number']}"
                assert saved["catalog"] == reference.catalog(window)
                totals["commits"] += 1
                totals["peak_snapshot_bytes"] = max(totals["peak_snapshot_bytes"], snapshot.stat().st_size)
                cursor = chain.safe
                chain.safe = min(chain.last, cursor + BATCH)
                chain.finalized = max(chain.first, chain.safe - BATCH)
            if not once:
                proc.terminate()
            peak = finish(proc)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        logs.seek(0)
        fields = [json.loads(line)["fields"] for line in logs]
        health = [row for row in fields if row.get("live")]
        assert health and not any(h["report_failures"] or h["gaps"] or h["retries"] for h in health)
        if once:
            # Historical data must never make this service ready.
            assert proc.returncode == 1 and not any(h["ready"] for h in health)
            assert "incomplete or stale" in fields[-1]["error"]
        else:
            assert proc.returncode == 0 and health[-1]["ready"]
        assert bool(kinds["malformed"]) == any("malformed_logs" in row for row in fields)
    assert set(chain.requests) == ALLOWED
    assert chain.requests["eth_getBlockReceipts"] == chain.requests["eth_getLogs"] == len(chain.headers)
    details = dict(reports_sha256=digest.hexdigest()) if once else dict(simulated_seconds=len(chain.headers) * 12)
    return dict(workload="recorded" if once else "accelerated", first=chain.first, last=chain.last,
                blocks=len(chain.headers), seconds=round(time.monotonic() - started, 3),
                peak_monitor_rss_kib=peak,
                reads=chain.requests, **totals, events=kinds, gaps=0, duplicate_reports=0,
                mismatches=0, unexpected_methods=0, ready=health[-1]["ready"],
                **details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--archive", type=Path, help="directory with headers.jsonl and receipt arrays named by hex height")
    inputs.add_argument("--blocks", type=int, default=7200, help="number of synthetic 12-second slots (maximum 7200)")
    args = parser.parse_args()
    if not 1 <= args.blocks <= 7200:
        parser.error("--blocks must be between 1 and 7200")
    workload = Workload(args.blocks, args.archive)
    with serve(workload) as rpc, tempfile.TemporaryDirectory() as directory:
        result = exercise(args.binary.resolve(), workload, Path(directory), rpc)
    print(json.dumps(result, sort_keys=True))
