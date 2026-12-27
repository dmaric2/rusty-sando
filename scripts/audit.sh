#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../bot"
mkdir -p evidence
status=0
cargo audit --json >evidence/audit.json || status=$?
# Preserve the unfiltered findings even when the candidate review fails.
review=0
python3 ../scripts/check-advisories.py "$status" "$@" || review=$?
cargo deny --locked check
exit "$review"
