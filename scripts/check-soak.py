#!/usr/bin/env python3
"""Continuously compare archived monitor windows with an independent HTTPS reader."""
import argparse
from collections import Counter, deque
import fcntl
import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import time
import urllib.parse
import urllib.request

import reference
from soak import save, utc

MAX_READS = 18_000
MAX_RESPONSE = 16 * 1024**2


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Reader:
    def __init__(self, endpoint, log, fallback=None):
        self.endpoints = {}
        for address in [endpoint] + ([fallback] if fallback else []):
            url = urllib.parse.urlsplit(address)
            if url.scheme != "https" or not url.hostname or url.username is not None or url.fragment:
                raise SystemExit("Set reference URLs to independent HTTPS endpoints without user info")
            self.endpoints[url.hostname] = address
        self.hosts = list(self.endpoints)
        self.preferred = 0
        self.by_host = Counter()
        self.used = set()
        self.log = log
        self.client = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))
        self.next_read = 0
        self.calls = Counter()
        self.retries = 0
        log.seek(0)
        for line in log:
            _, method, _, attempt, *source = line.split()
            host = source[0] if source else self.hosts[0]
            self.by_host[host] += 1
            self.calls[method] += 1
            self.retries += int(attempt != "0")

    def read(self, method, params):
        if method not in ("eth_getBlockReceipts", "eth_getBlockByNumber"):
            raise ValueError("Unexpected RPC method")
        body = json.dumps(dict(id=1, jsonrpc="2.0", method=method, params=params)).encode()
        for attempt in range(5):
            if self.calls.total() >= MAX_READS:
                raise RuntimeError("Reference read budget exhausted")
            time.sleep(max(0, self.next_read - time.monotonic()))
            self.next_read = time.monotonic() + 6
            self.calls[method] += 1
            self.retries += int(attempt > 0)
            # Switch only on failed reads. A disagreement never selects a different answer.
            index = (self.preferred + attempt) % len(self.hosts)
            host = self.hosts[index]
            request = urllib.request.Request(self.endpoints[host], body, {
                "Content-Type": "application/json", "User-Agent": "rusty-sando-fixtures",
            })
            self.by_host[host] += 1
            print(utc(time.time()), method, params[0], attempt, host, file=self.log)
            try:
                with self.client.open(request, timeout=20) as response:
                    raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise RuntimeError("Oversized reference response")
                data = json.loads(raw)
                if (data.get("id") == 1 and data.get("jsonrpc") == "2.0"
                        and "error" not in data and data.get("result") is not None):
                    self.preferred = index
                    self.used.add(host)
                    return data["result"]
            except (OSError, ValueError, http.client.HTTPException):
                pass
            self.next_read = time.monotonic() + 10 * 2**attempt
        raise RuntimeError("Reference read failed after bounded retries")

    def compare(self, report, check_header):
        header = report["block"]
        n = header["number"]
        receipts = self.read("eth_getBlockReceipts", [n])
        # Every receipt must match the block hash, number and transaction order.
        # Check full headers at each checkpoint boundary and for empty blocks.
        hashes = [r["transactionHash"] for r in receipts]
        assert len(set(hashes)) == len(hashes)
        if check_header or not receipts:
            block = self.read("eth_getBlockByNumber", [n, False])
            assert all(block[k] == v for k, v in header.items())
            assert block["transactions"] == hashes
        for receipt in receipts:
            for entry in receipt["logs"]:
                if "blockTimestamp" in entry:
                    assert entry["blockTimestamp"] == header["timestamp"]
        assert report == reference.report(header, receipts)


def digest(report):
    return hashlib.sha256(json.dumps(report, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def reconcile(row, directory, canonical, finalized):
    """Check the stored window, its overlap, the new suffix and the catalog."""
    added, orphaned = row["added"], row["orphaned"]
    if "window" not in row:
        assert not added and not orphaned and canonical[-1][0] == row["tip"]
        return [], finalized
    assert 0 <= orphaned <= len(canonical) and 0 <= added <= 64
    if orphaned:
        assert int(canonical[-orphaned][0]["number"], 16) > finalized
        del canonical[-orphaned:]
    name = row["window"]
    assert Path(name).name == name and name.endswith(".json.gz")
    with gzip.open(directory / "windows" / name) as source:
        state = json.load(source)["state"]
    reports = state["reports"]
    assert state["chain_id"] == state["schema"] == 1
    assert reports[-1]["block"] == row["tip"] and int(row["tip"]["number"], 16) <= row["safe"]
    assert len(reports) == min(len(canonical) + added, 96)
    assert state["catalog"] == reference.catalog(reports)
    prefix = len(reports) - added
    if prefix:
        assert canonical[-prefix:] == [(r["block"], digest(r)) for r in reports[:prefix]]
    new = reports[prefix:]
    assert row["unknown_logs"] == sum(r["unknown_logs"] for r in new)
    assert row["malformed_logs"] == sum(e["decoded"]["event"] == "malformed" for r in new for e in r["events"])
    for report in new:
        header = report["block"]
        if canonical:
            last = canonical[-1][0]
            assert int(header["number"], 16) == int(last["number"], 16) + 1
            assert header["parentHash"] == last["hash"]
            assert int(header["timestamp"], 16) > int(last["timestamp"], 16)
        positions = [e["log_index"] for e in report["events"]]
        assert positions == sorted(set(positions))
        canonical.append((header, digest(report)))
    anchor = state["finalized"]
    assert int(anchor["number"], 16) >= finalized and any(r["block"] == anchor for r in reports)
    return new, int(anchor["number"], 16)


def verify(directory, reader, evidence):
    path = directory / "verification.json"
    initial = json.loads((directory / "status.json").read_bytes())
    if initial["endpoint_host"] in reader.hosts:
        raise SystemExit("Use a separate provider for comparison")
    summary = dict(status="checking", reference_hosts=reader.hosts, read_budget=MAX_READS,
                   verified=0, mismatches=0, unavailable=0, intervals=0, transactions=0,
                   events=0, failed_transactions=0, unknown_logs=0, orphaned=0)
    canonical = []
    finalized = -1
    evidence.seek(0)
    previous = deque(map(json.loads, evidence))
    save(path, summary)

    def update():
        summary.update(updated=utc(time.time()), reads=reader.calls, reads_by_host=reader.by_host,
                       retries=reader.retries,
                       canonical_blocks=len(canonical))
        save(path, summary)

    with (directory / "progress.jsonl").open() as progress:
        while True:
            position = progress.tell()
            line = progress.readline()
            if not line.endswith("\n"):
                progress.seek(position)
                status = json.loads((directory / "status.json").read_bytes())
                if status["status"] == "running":
                    time.sleep(5)
                    continue
                if progress.tell() < os.fstat(progress.fileno()).st_size:
                    assert not line, "Truncated progress record"
                    continue
                assert status["intervals"] == summary["intervals"]
                assert not previous, "More checks than published reports"
                assert summary["verified"] + summary["mismatches"] + summary["unavailable"] == status["added"]
                assert summary["orphaned"] == status["orphaned"]
                if canonical:
                    assert canonical[-1][0] == status["tip"]
                health = status.get("health", {})
                complete = (status["status"] == "elapsed" and status["elapsed_seconds"] >= status["duration_seconds"]
                            and health.get("ready") and status["longest_heartbeat_gap_seconds"] <= 60
                            and not health.get("gaps") and not summary["mismatches"] and not summary["unavailable"]
                            and summary["verified"] > 0)
                summary["status"] = "matched" if complete else "review"
                update()
                return complete
            row = json.loads(line)
            reports, finalized = reconcile(row, directory, canonical, finalized)
            summary["orphaned"] += row["orphaned"]
            for i, report in enumerate(reports):
                header = report["block"]
                fingerprint = digest(report)
                if previous:
                    saved = previous.popleft()
                    assert saved["block"] == header and saved["sha256"] == fingerprint
                    result = saved["result"]
                else:
                    reader.used.clear()
                    try:
                        reader.compare(report, check_header=i in (0, len(reports) - 1))
                        result = "verified"
                    except (AssertionError, KeyError, ValueError, TypeError, IndexError):
                        result = "mismatches"
                    except RuntimeError:
                        result = "unavailable"
                    print(json.dumps(dict(block=header, sha256=fingerprint, result=result,
                                          sources=sorted(reader.used))), file=evidence)
                assert result in ("verified", "mismatches", "unavailable")
                summary[result] += 1
                summary["transactions"] += report["transactions"]
                summary["failed_transactions"] += len(report["failed_transactions"])
                summary["unknown_logs"] += report["unknown_logs"]
                summary["events"] += len(report["events"])
                summary["last_checked"] = int(header["number"], 16)
                update()
            summary["intervals"] += 1
            update()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory created by soak.py")
    parser.add_argument("--resume", action="store_true", help="reuse previously verified reports and count prior reads")
    args = parser.parse_args()
    directory = args.directory
    if not __debug__:
        raise SystemExit("Enable assertions for the independent check")
    mode = "a+" if args.resume else "x+"
    with (directory / "reference.log").open(mode, buffering=1) as log, \
            (directory / "checks.jsonl").open(mode, buffering=1) as evidence:
        fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
        reader = Reader(os.environ.get("REFERENCE_RPC_URL", ""), log, os.environ.get("REFERENCE_FALLBACK_URL"))
        if not verify(directory, reader, evidence):
            raise SystemExit("Review incomplete or mismatched trial evidence")
