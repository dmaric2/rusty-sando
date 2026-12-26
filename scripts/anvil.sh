#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../bot"
anvil --version | grep -F 'Version: 1.11.0'
temp=$(mktemp -d)
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
anvil --silent --host 127.0.0.1 --port "$port" --accounts 0 --chain-id 1 --block-time 1 >"$temp/anvil.log" 2>&1 &
node=$!
cleanup() {
  if [[ -n ${monitor:-} ]]; then kill "$monitor" 2>/dev/null || true; fi
  kill "$node" 2>/dev/null || true
  wait "$node" || true
  rm -rf "$temp"
}
trap cleanup EXIT
export ANVIL_URL="http://127.0.0.1:$port"
for _ in {1..100}; do
  if curl -sf "$ANVIL_URL" -H 'content-type: application/json' --data '{"id":1,"jsonrpc":"2.0","method":"eth_chainId","params":[]}' | grep -q '0x1'; then break; fi
  sleep .1
done
cargo test --locked --offline -p artemis-core --test main -- --ignored --exact anvil_confirmed_reader | tee "$temp/reader"
grep -q '1 passed' "$temp/reader"
RPC_URL=$ANVIL_URL HEADS_URL="ws://127.0.0.1:$port" STATE_DIR="$temp/store" POLL_SECS=60 \
  target/release/rusty-sando monitor >"$temp/tips" 2>"$temp/health" &
monitor=$!
for _ in {1..100}; do
  if [[ $(wc -l < "$temp/tips") -ge 2 ]]; then break; fi
  sleep .1
done
kill -TERM "$monitor"
wait "$monitor"
unset monitor
grep -q '"ready":true' "$temp/health"
test "$(wc -l < "$temp/tips")" -ge 2
