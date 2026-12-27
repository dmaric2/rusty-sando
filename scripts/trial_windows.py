"""Shared checkpoint checks for the live reference reader and offline review."""
import gzip
import hashlib
import json
import re

import reference

MAX_REFERENCE_READS = 18_000
MAX_SNAPSHOT = 64 * 1024**2


def read_window(directory, row):
    if "window" not in row:
        return None, None
    name = row["window"]
    assert re.fullmatch(r"[0-9]{5}\.json\.gz", name)
    with gzip.open(directory / "windows" / name) as source:
        raw = source.read(MAX_SNAPSHOT + 1)
    assert len(raw) <= MAX_SNAPSHOT
    return json.loads(raw)["state"], raw


def digest(report):
    return hashlib.sha256(json.dumps(report, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def reconcile(row, state, canonical, finalized):
    """Check the stored window, its overlap, the new suffix and the catalog."""
    added, orphaned = row["added"], row["orphaned"]
    if "window" not in row:
        assert state is None and not added and not orphaned and canonical[-1][0] == row["tip"]
        assert not row["unknown_logs"] and not row["malformed_logs"]
        return [], finalized
    assert 0 <= orphaned <= len(canonical) and 0 <= added <= 64
    if orphaned:
        assert int(canonical[-orphaned][0]["number"], 16) > finalized
        del canonical[-orphaned:]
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
