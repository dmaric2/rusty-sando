#!/usr/bin/env python3
"""Measure a real-time read-only monitor, keeping each changed checkpoint for review."""
from argparse import ArgumentParser
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import time
from urllib.parse import urlsplit

MAX_READS = 36_000
MAX_ARCHIVE = 4 * 1024**3


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temp.replace(path)


def capture(binary, directory, seconds, period):
    endpoint = os.environ.get("RPC_URL")
    if not endpoint:
        raise SystemExit("Set RPC_URL before starting a trial")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    windows = directory / "windows"
    windows.mkdir()
    snapshot = directory / "state/reports.json"
    status = directory / "status.json"
    params = dict(BATCH="64", RETENTION="96", RETRIES="2", POLL_SECS=str(period),
                  FRESHNESS_SECS="1800", TIMEOUT_MS="10000", CHAIN_ID="1")
    env = dict(params, RPC_URL=endpoint, STATE_DIR=str(snapshot.parent))
    summary = dict(binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                   endpoint_host=urlsplit(endpoint).hostname, config=params, duration_seconds=seconds,
                   read_budget=MAX_READS, archive_budget_bytes=MAX_ARCHIVE, archive_bytes=0,
                   intervals=0, checkpoints=0, added=0, orphaned=0, peak_snapshot_bytes=0,
                   ready_samples=0, unready_samples=0, longest_heartbeat_gap_seconds=0,
                   peak_rss_kib=0, status="running")
    interrupted = False

    def stop(*_):
        nonlocal interrupted
        interrupted = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    start = time.time()
    deadline = start + seconds
    summary.update(started=utc(start), scheduled_end=utc(deadline))
    save(status, summary)
    last_inode = None
    last_heartbeat = last_save = start
    with (directory / "progress.jsonl").open("x", buffering=1) as progress, \
            (directory / "diagnostics.jsonl").open("xb", buffering=0) as diagnostics, \
            subprocess.Popen([binary, "monitor"], env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, bufsize=0) as proc:
        try:
            while not interrupted and time.time() < deadline:
                inputs, _, _ = select.select([proc.stdout, proc.stderr], [], [], 1)
                for stream in inputs:
                    line = stream.readline()
                    if not line:
                        raise RuntimeError("Monitor stopped early. Inspect diagnostics.jsonl")
                    now = time.time()
                    if stream == proc.stderr:
                        diagnostics.write(line)
                        fields = json.loads(line)["fields"]
                        if fields.get("live"):
                            summary["health"] = fields
                            summary["ready_samples" if fields["ready"] else "unready_samples"] += 1
                            summary["longest_heartbeat_gap_seconds"] = max(
                                summary["longest_heartbeat_gap_seconds"], round(now - last_heartbeat, 3))
                            last_heartbeat = now
                            if fields["requests"] > MAX_READS - 512:
                                raise RuntimeError("Insufficient budget for another interval")
                        continue

                    row = json.loads(line)
                    summary["intervals"] += 1
                    summary["added"] += row["added"]
                    summary["orphaned"] += row["orphaned"]
                    summary["tip"] = row["tip"]
                    summary["last_interval"] = utc(now)
                    row["observed"] = utc(now)
                    with snapshot.open("rb") as source:
                        info = os.fstat(source.fileno())
                        if info.st_ino != last_inode:
                            if shutil.disk_usage(directory).free < 512 * 1024**2:
                                raise RuntimeError("Low disk space")
                            filename = f'{summary["checkpoints"] + 1:05d}.json.gz'
                            temp = windows / "next"
                            with gzip.open(temp, "wb", compresslevel=1) as output:
                                shutil.copyfileobj(source, output)
                            summary["archive_bytes"] += temp.stat().st_size
                            if summary["archive_bytes"] > MAX_ARCHIVE:
                                temp.unlink()
                                raise RuntimeError("Trial archive exceeded its budget")
                            temp.replace(windows / filename)
                            summary["checkpoints"] += 1
                            summary["peak_snapshot_bytes"] = max(summary["peak_snapshot_bytes"], info.st_size)
                            row["window"] = filename
                            last_inode = info.st_ino
                        elif row["added"] or row["orphaned"]:
                            raise RuntimeError("Missing new checkpoint")
                    print(json.dumps(row), file=progress)

                now = time.time()
                if now - last_save >= 5 or proc.stdout in inputs:
                    for entry in Path(f"/proc/{proc.pid}/status").read_text().splitlines():
                        if entry.startswith("VmHWM:"):
                            summary["peak_rss_kib"] = max(summary["peak_rss_kib"], int(entry.split()[1]))
                    summary.update(updated=utc(now), elapsed_seconds=round(now - start, 3))
                    save(status, summary)
                    last_save = now
            summary["status"] = "interrupted" if interrupted else "elapsed"
        except Exception:
            summary["status"] = "failed"
            raise
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=7)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            if proc.returncode or summary["status"] == "running":
                summary["status"] = "failed"
            summary.update(stopped=utc(time.time()), elapsed_seconds=round(time.time() - start, 3),
                           exit_code=proc.returncode)
            save(status, summary)
    if summary["status"] != "elapsed":
        raise SystemExit("Trial did not run for the requested duration")
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("directory", type=Path, help="fresh private path outside the checkout")
    parser.add_argument("--seconds", type=int, default=86400)
    parser.add_argument("--period", type=int, default=60)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 86400 or not 1 <= args.period <= 300:
        parser.error("Use 1–86400 seconds and a polling period of 1–300 seconds")
    capture(args.binary.resolve(), args.directory.resolve(), args.seconds, args.period)
