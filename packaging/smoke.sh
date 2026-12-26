#!/usr/bin/env bash
# Daemonless image check, with optional rollback to an earlier binary and its snapshot.
set -euo pipefail
candidate=${1:?Supply a dist/ version directory}
previous=${2:-}
work=$(mktemp -d)
mkdir "$work/layout" "$work/state"
tar -xf "$candidate/image.tar" -C "$work/layout"
reference=$(umoci ls --layout "$work/layout")
umoci unpack --rootless --image "$work/layout:$reference" "$work/bundle"
jq -e '.process.user.uid == 65532 and .process.user.gid == 65532' "$work/bundle/config.json"
root="$work/bundle/rootfs"
cmp "$candidate/rusty-sando" "$root/rusty-sando"
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
anvil --host 127.0.0.1 --port "$port" --silent --chain-id 1 --accounts 0 &
node=$!
cleanup() {
  kill "$node" 2>/dev/null || true
  wait "$node" || true
  rm -rf "$work"
}
trap cleanup EXIT
sleep .5
run_image() {
  local executable=$1
  shift
  bwrap --unshare-user --unshare-pid --uid 65532 --gid 65532 --cap-drop ALL \
    --ro-bind "$root" / --ro-bind "$executable" /rusty-sando --bind "$work/state" /state \
    --clearenv --setenv STATE_DIR /state --setenv RPC_URL "http://127.0.0.1:$port" -- /rusty-sando "$@"
}
if [[ -n $previous ]]; then
  run_image "$previous/rusty-sando" monitor --once | jq -e '.added == 1'
  cp "$work/state/reports.json" "$work/saved"
fi
run_image "$root/rusty-sando" replay | jq -e '.gas_used == 106534'
run_image "$root/rusty-sando" monitor --once
run_image "$root/rusty-sando" monitor --once | jq -e '.added == 0'
if [[ -n $previous ]]; then
  cp "$work/saved" "$work/state/reports.json"
  run_image "$previous/rusty-sando" monitor --once | jq -e '.added == 0'
  cmp "$work/saved" "$work/state/reports.json"
fi
