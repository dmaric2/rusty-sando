#!/usr/bin/env bash
# Keep loopback available for the RPC stub and local Anvil.
set -euo pipefail
export CARGO_NET_OFFLINE=true
if unshare --user --map-root-user --net true 2>/dev/null; then
  exec unshare --user --map-root-user --net bash -c 'ip link set lo up && exec "$@"' bash "$@"
fi
# Some hosted Linux runners restrict unprivileged user namespaces.
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  exec sudo unshare --net bash -c '
    ip link set lo up || exit 1
    exec setpriv --reuid="$1" --regid="$2" --init-groups env HOME="$3" PATH="$4" CARGO_NET_OFFLINE=true "${@:5}"
  ' bash "$(id -u)" "$(id -g)" "$HOME" "$PATH" "$@"
fi
echo "Network namespaces unavailable. Run checks in an isolated Linux environment." >&2
exit 1
