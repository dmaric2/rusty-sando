#!/usr/bin/env python3
"""Review a trial offline. Only a complete, matched 24-hour run exits successfully."""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
from itertools import islice
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from rpc_stub import RecordingChain, serve
from soak import MAX_ARCHIVE, MAX_READS, utc
from trial_windows import MAX_REFERENCE_READS, read_window, reconcile

DAY = 86_400
HEADERS = "eth_getBlockByNumber"
RECEIPTS = "eth_getBlockReceipts"


def timestamp(value):
    dt = datetime.fromisoformat(value)
    assert dt.tzinfo is not None
    return dt.timestamp()


def samples(path, count, live):
    """The producer appends a row before publishing its count by atomic rename."""
    with path.open() as source:
        for line in islice(source, count):
            yield json.loads(line)
        if not live:
            assert not source.readline(), "unexpected trailing evidence"


class PinnedHeaders(RecordingChain):
    """The executable verifies each checksum on a disposable copy with no new heights."""

    def result(self, method, params):
        if method == "eth_chainId":
            assert not params
            return "0x1"
        assert method == HEADERS
        tag, full = params
        assert full is False
        return dict(self.pins[tag], transactions=[])

    def reopen(self, binary, env, snapshot, state, raw):
        anchor, tip = state["finalized"], state["reports"][-1]["block"]
        self.pins = {"finalized": anchor, "safe": tip, anchor["number"]: anchor, tip["number"]: tip}
        snapshot.write_bytes(raw)
        proc = subprocess.run([binary, "monitor", "--once"], env=env, capture_output=True, timeout=15)
        stale = proc.returncode == 1 and b"interval is incomplete or stale" in proc.stderr
        assert proc.returncode == 0 or stale, "checkpoint rejected by the reviewed binary"
        row = json.loads(proc.stdout)
        assert row["tip"] == tip and row["added"] == row["orphaned"] == 0
        assert snapshot.read_bytes() == raw, "checkpoint changed on restart"


def heartbeat(directory, status, start, end):
    ready = unready = recoveries = lag = depth = 0
    longest = silence = 0
    previous = start
    first = outage = last = None
    with (directory / "diagnostics.jsonl").open() as source:
        for line in source:
            entry = json.loads(line)
            fields = entry["fields"]
            if not fields.get("live"):
                continue
            now = timestamp(entry["timestamp"])
            assert now >= previous, "heartbeat clock moved backwards"
            silence = max(silence, now - previous)
            previous, last = now, fields
            lag = max(lag, fields["confirmed_lag"])
            depth = max(depth, fields["queue_depth"])
            if fields["ready"]:
                ready += 1
                if first is None:
                    first = now
                if outage is not None:
                    recoveries += 1
                    longest = max(longest, now - outage)
                    outage = None
            else:
                unready += 1
                if first is not None and outage is None:
                    outage = now
            if status["status"] == "running" and ready + unready == status["ready_samples"] + status["unready_samples"]:
                break
    assert (ready, unready, last) == (status["ready_samples"], status["unready_samples"], status["health"]), \
        "health log differs from capture summary"
    assert previous < end + 1, "heartbeat after end of capture"
    return dict(ready_samples=ready, unready_samples=unready, peak_lag=lag, peak_queue_depth=depth,
                longest_silence_seconds=round(max(silence, end - previous, status["longest_heartbeat_gap_seconds"]), 3),
                first_ready_seconds=round(first - start, 3) if first else None,
                recovered_interruptions=recoveries, longest_recovery_seconds=round(longest, 3),
                **{k: last[k] for k in ("ready", "gaps", "reorgs", "report_failures", "requests", "retries")})


def reference_reads(directory, verification, required):
    calls, hosts, observed = Counter(), Counter(), Counter()
    retries = 0
    providers = verification["reference_hosts"]
    with (directory / "reference.log").open() as source:
        for line in source:
            _, method, height, attempt, *origin = line.split()
            # Before fallback support, the ledger had one implicit provider.
            assert len(origin) <= 1 and method in (HEADERS, RECEIPTS)
            host = origin[0] if origin else providers[0]
            assert host in providers
            calls[method] += 1
            hosts[host] += 1
            if int(attempt) == 0:
                observed[method, height] += 1
            else:
                retries += 1
    assert required <= observed, "missing receipt or boundary header reads"
    assert calls == verification["reads"] and hosts == verification["reads_by_host"], "reference read totals differ"
    assert retries == verification["retries"], "reference retry count differs"


def checkpoints(directory, binary, status, verification):
    running = status["status"] == "running"
    checking = verification["status"] == "checking"
    checked = min(status["added"], sum(verification[k] for k in ("verified", "mismatches", "unavailable")))
    progress = samples(directory / "progress.jsonl", status["intervals"], running)
    evidence = samples(directory / "checks.jsonl", checked, checking)
    required, totals, results = Counter(), Counter(), Counter()
    positions, canonical = set(), []
    finalized = -1
    count = intervals = archived = peak = orphaned = malformed = 0
    chain = PinnedHeaders()
    with tempfile.TemporaryDirectory() as work, serve(chain) as server:
        env = dict(RPC_URL=f"http://127.0.0.1:{server.server_port}", STATE_DIR=work, RETRIES="0")
        snapshot = Path(work) / "reports.json"
        for row in progress:
            intervals += 1
            orphaned += row["orphaned"]
            malformed += row["malformed_logs"]
            if "window" in row:
                count += 1
                assert row["window"] == f"{count:05d}.json.gz", "missing or repeated checkpoint"
                archived += (directory / "windows" / row["window"]).stat().st_size
            state, raw = read_window(directory, row)
            reports, finalized = reconcile(row, state, canonical, finalized)
            if raw is not None:
                peak = max(peak, len(raw))
                chain.reopen(binary, env, snapshot, state, raw)
            for i, report in enumerate(reports):
                block, digest = canonical[len(canonical) - len(reports) + i]
                height = block["number"]
                position = (height, block["hash"])
                assert position not in positions, "duplicate report"
                positions.add(position)
                if len(positions) <= checked:
                    check = next(evidence, None)
                    assert check and check["block"] == block and check["sha256"] == digest, "report evidence differs"
                    assert check["result"] in ("verified", "mismatches", "unavailable")
                    results[check["result"]] += 1
                required[RECEIPTS, height] += 1
                if i in (0, len(reports) - 1) or not report["transactions"]:
                    required[HEADERS, height] += 1
                totals.update(transactions=report["transactions"], events=len(report["events"]),
                              failed_transactions=len(report["failed_transactions"]), unknown_logs=report["unknown_logs"])
        assert count and chain.requests["eth_chainId"] == count, "no checkpoint restart evidence"
        if not running:
            assert snapshot.read_bytes() == (directory / "state/reports.json").read_bytes(), "final snapshot differs"
    assert intervals == status["intervals"] and len(positions) == status["added"] and orphaned == status["orphaned"]
    assert count == status["checkpoints"] and archived == status["archive_bytes"] and peak == status["peak_snapshot_bytes"]
    assert canonical[-1][0] == status["tip"] and next(evidence, None) is None
    if not checking:
        assert not running and checked == status["added"], "incomplete independent comparison"
        assert verification["intervals"] == intervals and verification["orphaned"] == orphaned
        assert verification["canonical_blocks"] == len(canonical)
        assert verification["last_checked"] == int(status["tip"]["number"], 16)
        assert all(verification[key] == value for key, value in totals.items()), "independent totals differ"
        assert all(results[k] == verification[k] for k in ("verified", "mismatches", "unavailable"))
        reference_reads(directory, verification, required)
    return dict(first_height=int(canonical[0][0]["number"], 16), last_height=int(canonical[-1][0]["number"], 16),
                intervals=intervals, checkpoints=count, added=len(positions), orphaned=orphaned, duplicates=0,
                verified=results["verified"], mismatches=results["mismatches"], unavailable=results["unavailable"],
                pending=len(positions) - checked, malformed_logs=malformed, archive_bytes=archived,
                peak_snapshot_bytes=peak, **totals)


def review(directory, binary, expected):
    if not __debug__:
        raise SystemExit("Enable assertions to review trial evidence")
    status = json.loads((directory / "status.json").read_bytes())
    verification = json.loads((directory / "verification.json").read_bytes())
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    assert digest == expected["sha256"]["rusty-sando"] == status["binary_sha256"], "trial binary digest differs"
    assert status["endpoint_host"] not in verification["reference_hosts"], "reference shares the monitor provider"
    start = timestamp(status["started"])
    end = timestamp(status.get("stopped", status.get("updated")))
    elapsed = status["elapsed_seconds"]
    health = heartbeat(directory, status, start, end)
    blocks = checkpoints(directory, binary.resolve(), status, verification)
    reads = sum(verification["reads"].values())
    holds = []
    if (status["duration_seconds"] != DAY or timestamp(status["scheduled_end"]) - start != DAY
            or abs(end - start - elapsed) > 1.01):
        holds.append("duration")
    if status["status"] != "running" and (status["status"] != "elapsed" or status.get("exit_code") != 0
                                         or "stopped" not in status or elapsed < DAY or end - start < DAY):
        holds.append("incomplete capture")
    if verification["status"] not in ("matched", "checking") or blocks["mismatches"] or blocks["unavailable"]:
        holds.append("independent comparison")
    if health["longest_silence_seconds"] > 60 or health["gaps"] or not health["ready"]:
        holds.append("health")
    if health["requests"] > MAX_READS or reads > MAX_REFERENCE_READS or blocks["archive_bytes"] > MAX_ARCHIVE:
        holds.append("budget")
    pending = status["status"] == "running" or verification["status"] == "checking"
    # Never include endpoints, log messages, paths or individual transactions in the public report.
    metrics = dict(elapsed_seconds=elapsed, peak_rss_kib=status["peak_rss_kib"], reference_reads=reads,
                   reference_retries=verification["retries"])
    assert all(value is None or isinstance(value, (int, float))
               for group in (metrics, health, blocks) for value in group.values())
    return dict(status="review" if holds else "pending" if pending else "matched", holds=holds,
                started=utc(start), observed_until=utc(end), binary_sha256=digest, health=health, blocks=blocks, **metrics)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="trial directory created by soak.py")
    parser.add_argument("binary", type=Path, help="trusted executable used for the trial")
    parser.add_argument("--expected", type=Path, required=True, help="independently reviewed release.json")
    args = parser.parse_args()
    try:
        summary = review(args.directory, args.binary, json.loads(args.expected.read_bytes()))
    except AssertionError as error:
        sys.exit(f"Review failed: {error or 'inconsistent trial evidence'}")
    except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError, IndexError, subprocess.TimeoutExpired):
        sys.exit("Review failed: missing, unreadable or invalid trial evidence")
    print(json.dumps(summary, indent=2, sort_keys=True, allow_nan=False))
    sys.exit({"matched": 0, "review": 1, "pending": 2}[summary["status"]])
