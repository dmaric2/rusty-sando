#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../contract"
test -f test/Sando.t.sol
test -f test/LilRouter.t.sol
test "$(git -C lib/forge-std rev-parse HEAD)" = 429be6ed31a005436cf769b5919680a53d3cefac
forge --version | grep -F 'Version: 1.11.0'
forge fmt --check
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
case ${1:-default} in
  default)
    version=0.9.0
    ../scripts/contract-fixtures.py
    ;;
  baseline)
    version=0.8.39
    export FOUNDRY_SOLC=$version
    ;;
  *) exit 2;;
esac
for profile in default post_cancun; do
  export FOUNDRY_PROFILE=$profile
  target=shanghai
  if [[ $profile == post_cancun ]]; then target=cancun; fi
  forge config --json | jq -e --arg version "$version" --arg evm "$target" \
    '.ffi == false and .solc == $version and .evm_version == $evm and .fuzz.runs == 1000'
  forge build --force --offline
  forge test --offline | tee "$temp/summary"
  grep -Fq '[PASS] testSepukku()' "$temp/summary"
  grep -Fq '[PASS] testUniswapV2()' "$temp/summary"
  grep -Fq '[PASS] testUnauthorizedAccessToCallback' "$temp/summary"
done
