#!/usr/bin/env python3
"""Record receipts for the reviewed 64-block sample or verify a monitor snapshot."""
from argparse import ArgumentParser
from collections import Counter
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import reference

HEADERS = Path(__file__).resolve().parents[1] / "docs/evidence/headers.jsonl"
MAX_BYTES = 16 * 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def capture(directory, endpoint, snapshot):
    if not __debug__:
        sys.exit("Enable Python assertions for receipt verification")
    url = urllib.parse.urlsplit(endpoint)
    if endpoint and (url.scheme != "https" or not url.hostname or url.username is not None or url.fragment):
        sys.exit("Set REFERENCE_RPC_URL to an HTTPS endpoint without user info or fragments")
    client = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))
    directory.mkdir(exist_ok=True, parents=True)
    if snapshot:
        state = json.loads(snapshot.read_bytes())["state"]
        if state["chain_id"] != 1 or state["schema"] != 1:
            sys.exit("Expected a mainnet schema-1 snapshot")
        headers = [r["block"] for r in state["reports"]]
    else:
        headers = [json.loads(line) for line in HEADERS.read_text().splitlines()]
    if not 1 <= len(headers) <= 256:
        sys.exit("Expected 1 to 256 headers")
    manifest = directory / "headers.jsonl"
    if manifest.exists() and [json.loads(line) for line in manifest.read_text().splitlines()] != headers:
        sys.exit("Conflicting headers in the destination")
    for i, header in enumerate(headers):
        number = header["number"]
        if number != hex(int(headers[0]["number"], 16) + i) or (i and header["parentHash"] != headers[i-1]["hash"]):
            sys.exit("Noncanonical or discontinuous headers")
        destination = directory / (number + ".json")
        if destination.exists():
            receipts = json.loads(destination.read_bytes())
        else:
            if not endpoint:
                sys.exit("Set REFERENCE_RPC_URL to fetch missing receipts")
            body = json.dumps(dict(id=1, jsonrpc="2.0", method="eth_getBlockReceipts", params=[number]))
            request = urllib.request.Request(endpoint, body.encode(), {
                "Content-Type": "application/json", "User-Agent": "rusty-sando-fixtures",
            })
            with client.open(request, timeout=25) as response:
                raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                sys.exit(f"Receipt response too large at {number}")
            data = json.loads(raw)
            if data.get("id") != 1 or data.get("jsonrpc") != "2.0" or "error" in data:
                sys.exit(f"RPC error at {number}. Check the endpoint and retry later.")
            receipts = data.get("result")
        if not isinstance(receipts, list) or not receipts or not all(
            tx["blockHash"] == header["hash"] and tx["blockNumber"] == number for tx in receipts
        ):
            sys.exit(f"Missing or inconsistent receipt data at {number}")
        if not destination.exists():
            with destination.open("x") as output:
                json.dump(receipts, output, separators=(",", ":"))
            time.sleep(2)
        if snapshot and reference.report(header, receipts) != state["reports"][i]:
            sys.exit(f"Report mismatch at {number}")
    if not manifest.exists():
        with manifest.open("x") as output:
            for header in headers:
                print(json.dumps(header, separators=(",", ":")), file=output)
    if snapshot:
        reports = state["reports"]
        if state["catalog"] != reference.catalog(reports):
            sys.exit("Pool catalog mismatch")
        print(json.dumps(dict(first=int(headers[0]["number"], 16), last=int(headers[-1]["number"], 16),
                              blocks=len(reports), transactions=sum(row["transactions"] for row in reports),
                              failed_transactions=sum(len(row["failed_transactions"]) for row in reports),
                              unknown_logs=sum(row["unknown_logs"] for row in reports),
                              events=Counter(e["decoded"]["event"] for row in reports for e in row["events"]),
                              gaps=0, duplicate_reports=0, mismatches=0)))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--snapshot", type=Path, help="compare every retained report with the receipts")
    args = parser.parse_args()
    try:
        capture(args.directory, os.environ.get("REFERENCE_RPC_URL", ""), args.snapshot)
    except urllib.error.HTTPError as error:
        sys.exit(f"HTTP {error.code} from reference endpoint. Rerun to resume the capture.")
    except (OSError, ValueError, TypeError, KeyError):
        sys.exit("Could not read the recorded window. Check REFERENCE_RPC_URL, rate limits and local files.")
