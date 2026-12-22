#!/usr/bin/env bash
# Vyomi security pack: network lockdown for the workload on a GitHub-hosted (Ubuntu) runner.
#   lockdown.sh up <port>       create netns "wl" + veth, apply the nft table; the ONLY thing the workload can reach is tcp <port> on the host side
#   lockdown.sh selfcheck       run selfcheck.sh inside the namespace as the workload uid (non-zero exit if anything escapes)
#   lockdown.sh exec -- CMD...  run CMD inside the namespace as uid 65534, clean environment, simulator endpoints pinned to the tunnel
#   lockdown.sh down            kill the tunnel, delete the nft table and the namespace (idempotent; safe under `if: always()`)
#   lockdown.sh print [port]    dry run: print every command and the nft text, execute nothing (what the local tests use)
# Needs root and Linux (ip, nft, setpriv). The nft text comes from lockdown_nft.py (compiled by core/netsim/lockdown.py).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NS=wl; HOST_IF=vh; NS_IF=vw; HOST_IP=10.200.0.1; NS_IP=10.200.0.2; CIDR=30
STATE_DIR=${VYOMI_PACK_STATE_DIR:-/run/vyomi-pack}
PORT_FILE="$STATE_DIR/port"
PID_FILE="$STATE_DIR/tunnel.pid"
DRY=0

die() { echo "lockdown.sh: $*" >&2; exit 2; }
run() { if [ "$DRY" = 1 ]; then printf '+'; printf ' %q' "$@"; printf '\n'; else "$@"; fi; }
valid_port() { [[ "$1" =~ ^[0-9]+$ ]] && [ "$1" -ge 1 ] && [ "$1" -le 65535 ]; }

nft_text() {
  if [ -f "$HERE/lockdown_nft.py" ]; then
    python3 "$HERE/lockdown_nft.py" --port "$1" --host-if "$HOST_IF" --host-ip "$HOST_IP" --ns-ip "$NS_IP"
  elif [ "$DRY" = 1 ]; then
    echo "# (lockdown_nft.py not present in this checkout: the real run needs it, table inet vyomi, input+forward priority -10, only tcp dport $1 from $HOST_IF)"
  else
    die "lockdown_nft.py is missing next to this script; refusing to run without a firewall"
  fi
}

need_root() { [ "$DRY" = 1 ] && return 0; [ "$(uname -s)" = Linux ] || die "Linux only"; [ "$(id -u)" = 0 ] || die "must run as root"; }

cmd_up() {
  local port=${1:-}; valid_port "$port" || die "usage: lockdown.sh up <port>"
  need_root
  # Re-runnable: clear any previous table, namespace and interface first.
  run bash -c "nft delete table inet vyomi 2>/dev/null || true"
  run bash -c "ip netns del $NS 2>/dev/null || true"
  run bash -c "ip link del $HOST_IF 2>/dev/null || true"
  run ip netns add "$NS"
  run ip link add "$HOST_IF" type veth peer name "$NS_IF"
  run ip link set "$NS_IF" netns "$NS"
  run ip addr add "$HOST_IP/$CIDR" dev "$HOST_IF"
  run ip link set "$HOST_IF" up
  run ip netns exec "$NS" ip addr add "$NS_IP/$CIDR" dev "$NS_IF"
  run ip netns exec "$NS" ip link set "$NS_IF" up
  run ip netns exec "$NS" ip link set lo up
  run ip netns exec "$NS" ip route add default via "$HOST_IP"
  # No IPv6 inside the namespace; the nft forward chain drops everything the namespace tries to route onward.
  run ip netns exec "$NS" sysctl -qw net.ipv6.conf.all.disable_ipv6=1
  run ip netns exec "$NS" sysctl -qw net.ipv6.conf.default.disable_ipv6=1
  if [ "$DRY" = 1 ]; then
    echo "+ nft -f - <<'NFT'"; nft_text "$port"; echo NFT
  else
    nft_text "$port" | nft -f -
    mkdir -p "$STATE_DIR"; chmod 700 "$STATE_DIR"; echo "$port" > "$PORT_FILE"
  fi
  echo "lockdown up: netns $NS, workload may reach only tcp $HOST_IP:$port"
}

cmd_exec() {
  [ "${1:-}" = "--" ] && shift
  [ "$#" -ge 1 ] || die "usage: lockdown.sh exec -- CMD..."
  local port=${VYOMI_WORKLOAD_PORT:-}
  [ -n "$port" ] || { [ -f "$PORT_FILE" ] && port=$(cat "$PORT_FILE"); }
  valid_port "${port:-}" || die "no workload port: run 'lockdown.sh up <port>' first"
  need_root
  local ep="http://$HOST_IP:$port"
  # Nothing from the runner's environment is passed on: no GITHUB_TOKEN, no runner secret, no cloud credentials.
  local -a envv=(
    "PATH=${VYOMI_WORKLOAD_PATH:-/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin}" "HOME=/tmp/vyomi-workload" "TMPDIR=/tmp/vyomi-workload" "LANG=C.UTF-8"
    "AWS_ENDPOINT_URL=$ep" "AWS_ACCESS_KEY_ID=AKIAVYOMIPACKDUMMY" "AWS_SECRET_ACCESS_KEY=vyomi-pack-dummy-secret" "AWS_DEFAULT_REGION=us-east-1" "AWS_EC2_METADATA_DISABLED=true"
    "CLOUDSDK_API_ENDPOINT_OVERRIDES_STORAGE=$ep/" "CLOUDSDK_AUTH_DISABLE_CREDENTIALS=true" "CLOUDSDK_CORE_PROJECT=vyomi-pack" "STORAGE_EMULATOR_HOST=$ep"
    "AZURE_STORAGE_CONNECTION_STRING=DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey=dmFsdWU=;BlobEndpoint=$ep/devstoreaccount1;"
    "VYOMI_ENDPOINT=$ep"
  )
  if [ "$DRY" = 1 ]; then
    echo "+ install -d -o 65534 -g 65534 -m 700 /tmp/vyomi-workload"
    printf '+ ip netns exec %s setpriv --reuid=65534 --regid=65534 --clear-groups --no-new-privs env -i' "$NS"; printf ' %q' "${envv[@]}" "$@"; printf '\n'
    return 0
  fi
  install -d -o 65534 -g 65534 -m 700 /tmp/vyomi-workload
  exec ip netns exec "$NS" setpriv --reuid=65534 --regid=65534 --clear-groups --no-new-privs env -i "${envv[@]}" "$@"
}

cmd_selfcheck() {
  local port=${VYOMI_WORKLOAD_PORT:-}; [ -n "$port" ] || { [ -f "$PORT_FILE" ] && port=$(cat "$PORT_FILE"); }
  valid_port "${port:-}" || die "no workload port: run 'lockdown.sh up <port>' first"
  # The runner's own address (the one it reaches the internet with), looked up on the host side: the workload must not reach services on it.
  local runner_ip; runner_ip=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1)
  VYOMI_WORKLOAD_PORT=$port cmd_exec -- bash "$HERE/selfcheck.sh" "$HOST_IP" "$port" "${runner_ip:-}"
}

cmd_down() {
  [ "$DRY" = 1 ] || { [ "$(uname -s)" = Linux ] && [ "$(id -u)" = 0 ] || { echo "lockdown down: not root on Linux, nothing to do"; return 0; }; }
  if [ "$DRY" = 1 ]; then echo "+ kill the tunnel named in $PID_FILE"; elif [ -f "$PID_FILE" ]; then kill "$(cat "$PID_FILE")" 2>/dev/null || true; fi
  run bash -c "nft delete table inet vyomi 2>/dev/null || true"
  run bash -c "ip netns del $NS 2>/dev/null || true"
  run bash -c "ip link del $HOST_IF 2>/dev/null || true"
  [ "$DRY" = 1 ] || rm -f "$PORT_FILE" "$PID_FILE" "$STATE_DIR/secret" "$STATE_DIR/session"
  echo "lockdown down"
}

sub=${1:-}; [ "$#" -gt 0 ] && shift || true
case "$sub" in
  up) cmd_up "$@" ;;
  exec) cmd_exec "$@" ;;
  selfcheck) cmd_selfcheck ;;
  down) cmd_down ;;
  print) DRY=1; port=${1:-8091}; valid_port "$port" || die "usage: lockdown.sh print [port]"; export VYOMI_WORKLOAD_PORT=$port; cmd_up "$port"; cmd_exec -- bash pack/workload.sh; cmd_down ;;
  *) die "usage: lockdown.sh up <port> | selfcheck | exec -- CMD... | down | print [port]" ;;
esac
