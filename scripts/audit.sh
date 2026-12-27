#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../bot"
mkdir -p evidence
status=0
cargo audit --json >evidence/audit.json || status=$?
# Preserve the raw finding. Fail on scanner errors, new advisories or expired review.
test "$status" -le 1
python3 - "$status" <<'PY'
from datetime import date
import json
import sys
with open("evidence/audit.json") as source:
    report = json.load(source)
reviewed = {
    ("RUSTSEC-2026-0387", "crypto-bigint", "0.5.5"),
    ("RUSTSEC-2026-0543", "chrono", "0.4.46"),
    ("RUSTSEC-2024-0388", "derivative", "2.2.0"),
    ("RUSTSEC-2024-0436", "paste", "1.0.15"),
}
issues = report["vulnerabilities"]["list"]
if int(sys.argv[1]) and not issues:
    sys.exit("Audit did not finish")
findings = issues + [w for group in report["warnings"].values() for w in group]
summary = [
    dict(id=item["advisory"]["id"], package=item["package"]["name"], version=item["package"]["version"])
    for item in findings
]
with open("evidence/audit-summary.json", "w") as output:
    json.dump(dict(database=report["database"], lockfile=report["lockfile"], advisories=summary), output, indent=2)
    output.write("\n")
for item in summary:
    key = item["id"], item["package"], item["version"]
    if key not in reviewed or date.today() >= date(2027, 1, 26):
        sys.exit(f"Review required for {key}")
    print(f"Recorded exception until 2027-01-26 for {key}")
PY
cargo deny --locked check
