"""Independent report comparison for the recorded and time-compressed trials.

Read ABI words directly from the receipt corpus. No Rust output or ABI-generated
code supplies the expected values. This covers the layouts in the trial corpus.
"""
import json
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
EVENTS = json.loads((FIXTURES / "events.json").read_bytes())
UNINDEXED = json.loads((FIXTURES / "unindexed.json").read_bytes())
FACTORIES = [json.loads((FIXTURES / f"factory-v{v}.json").read_bytes()) for v in (2, 3)]


def address(word):
    assert len(word) == 32 and not any(word[:12])
    return "0x" + word[12:].hex()


def decode(log):
    if not log["topics"]:
        return None
    signature, *indexed = log["topics"]
    topics = [bytes.fromhex(t[2:]) for t in indexed]
    data = bytes.fromhex(log["data"][2:])
    words = [data[i:i+32] for i in range(0, len(data), 32)]
    shape = len(topics), len(data)
    if signature == EVENTS["transfer"]["topics"][0]:
        if shape == (2, 32):
            return {"event": "transfer", "from": address(topics[0]), "to": address(topics[1]),
                    "value": str(int.from_bytes(data))}
        if shape == (0, 96):
            return {"event": "unindexed_transfer", "from": address(words[0]), "to": address(words[1]),
                    "value_or_id": str(int.from_bytes(words[2]))}
        if shape != (3, 0):
            return {"event": "malformed"}
    if signature == EVENTS["v2"]["topics"][0]:
        assert shape == (2, 128)
        return dict(event="swap_v2", sender=address(topics[0]), to=address(topics[1]),
                    amount0_in=str(int.from_bytes(words[0])), amount1_in=str(int.from_bytes(words[1])),
                    amount0_out=str(int.from_bytes(words[2])), amount1_out=str(int.from_bytes(words[3])))
    if signature == EVENTS["v3"]["topics"][0]:
        assert shape == (2, 160)
        return dict(event="swap_v3", sender=address(topics[0]), recipient=address(topics[1]),
                    amount0=str(int.from_bytes(words[0], signed=True)),
                    amount1=str(int.from_bytes(words[1], signed=True)))
    for version, factory in enumerate(FACTORIES, 2):
        if (signature, log["address"]) == (factory["topics"][0], factory["address"]):
            assert shape == (version, 64)
            return dict(event="pool_created", token0=address(topics[0]), token1=address(topics[1]),
                        fee=None if version == 2 else int.from_bytes(topics[2]),
                        address=address(words[version - 2]))
    return None


def report(header, receipts):
    events, failed = [], []
    position = unknown = 0
    for i, receipt in enumerate(receipts):
        tx = receipt["transactionHash"]
        assert receipt["blockHash"] == header["hash"] and receipt["blockNumber"] == header["number"]
        assert receipt["transactionIndex"] == hex(i) and receipt["status"] in ("0x0", "0x1")
        if receipt["status"] == "0x0":
            failed.append(tx)
            assert not receipt["logs"]
        for log in receipt["logs"]:
            assert not log["removed"] and log["logIndex"] == hex(position)
            assert all(log[k] == receipt[k] for k in ("transactionHash", "transactionIndex", "blockHash", "blockNumber"))
            decoded = decode(log)
            if decoded is None:
                unknown += 1
            else:
                events.append(dict(transaction=tx, log_index=position, emitter=log["address"], decoded=decoded))
            position += 1
    return dict(block=header, transactions=len(receipts), failed_transactions=failed, unknown_logs=unknown, events=events)


def catalog(reports):
    records = {}
    for row in reports:
        header = row["block"]
        for event in row["events"]:
            decoded = event["decoded"]
            if decoded["event"] == "pool_created":
                pool = {k: v for k, v in decoded.items() if k != "event"}
                records.setdefault(pool["address"], dict(chain_id=1, number=int(header["number"], 16),
                                                         hash=header["hash"], pool=pool))
    return dict(schema=1, records=records)
