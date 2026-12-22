#!/usr/bin/env bash
# Vyomi security pack: runner agent. Run as root on a GitHub-hosted Ubuntu runner (the workflow template does this).
#   agent.sh <pairing_code> <relay_base>          e.g. agent.sh ABCDE23456 https://vyomi.cloud
# Redeems the single-use pairing code over HTTPS, locks the network down, starts vyomi-tunnel OUTSIDE the namespace dialling out to the
# portal relay, waits until the relay link and the browser tab are up, then proves the lockdown with selfcheck.sh. Exit non-zero on any failure.
set -euo pipefail

# First vyomi-tunnel release that contains pack mode (VYOMI_PACK_RELAY). The lead sets this when the release is cut.
TUNNEL_VERSION="1.5.0"
WORKLOAD_PORT=${VYOMI_PACK_WORKLOAD_PORT:-8091}
CONTROL_PORT=8090
HOST_IP=10.200.0.1

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_DIR=${VYOMI_PACK_STATE_DIR:-/run/vyomi-pack}
SECRET_FILE="$STATE_DIR/secret"
LOCKDOWN="$HERE/lockdown.sh"
TUNNEL=(vyomi-tunnel)
EXTRA_ENV=()
# The tunnel must outlive this step: a new session, and env -i below drops RUNNER_TRACKING_ID, which is how the Actions runner finds step children to kill.
SETSID=; command -v setsid >/dev/null 2>&1 && SETSID=setsid
WORKLOAD_HOST=$HOST_IP
LINK_WAIT=${VYOMI_PACK_LINK_WAIT:-60}
TAB_WAIT=${VYOMI_PACK_TAB_WAIT:-180}

die() { echo "::error::agent.sh: $*" >&2; echo "agent.sh: $*" >&2; exit 1; }
code=${1:-}; relay_base=${2:-}
[ -n "$code" ] && [ -n "$relay_base" ] || { echo "usage: agent.sh <pairing_code> <relay_base>" >&2; exit 2; }
relay_base=${relay_base%/}
[[ "$code" =~ ^[0-9A-Za-z]{6,32}$ ]] || die "the pairing code looks wrong"
echo "::add-mask::$code"

# Test seams (honoured only with VYOMI_PACK_TEST=1, so a workflow input cannot swap the firewall or the tunnel for something else).
if [ "${VYOMI_PACK_TEST:-}" = 1 ]; then
  [ -n "${VYOMI_PACK_LOCKDOWN:-}" ] && LOCKDOWN="$VYOMI_PACK_LOCKDOWN"
  [ -n "${VYOMI_PACK_TUNNEL_BIN:-}" ] && TUNNEL=(node "$VYOMI_PACK_TUNNEL_BIN")
  [ -n "${VYOMI_PACK_WORKLOAD_HOST:-}" ] && WORKLOAD_HOST="$VYOMI_PACK_WORKLOAD_HOST"
  [ -n "${VYOMI_PACK_CONTROL_PORT:-}" ] && CONTROL_PORT="$VYOMI_PACK_CONTROL_PORT"
  [ -n "${WS_PKG:-}" ] && EXTRA_ENV+=("WS_PKG=$WS_PKG")
else
  case "$relay_base" in https://*) ;; *) die "relay_base must be https://" ;; esac
  [ "$(id -u)" = 0 ] || die "must run as root"
  # Pinned install: the tunnel version is fixed here, not taken from the workflow inputs.
  npm i -g "vyomi-tunnel@$TUNNEL_VERSION" "ws@8" >/dev/null 2>&1 || die "npm install of vyomi-tunnel@$TUNNEL_VERSION failed"
fi
command -v python3 >/dev/null || die "python3 is required"
command -v curl >/dev/null || die "curl is required"

# 1. Redeem the pairing code (single use). The response holds the runner secret: it goes to a root-only file and nowhere else.
install -d -m 700 "$STATE_DIR"
resp=$(curl -fsS --max-time 30 -X POST -H 'content-type: application/json' --data "$(python3 -c 'import json,sys;print(json.dumps({"code":sys.argv[1]}))' "$code")" "$relay_base/api/pack/relay/redeem") \
  || die "the relay refused the pairing code (used, expired, or the kill switch is on)"
umask 077
python3 - "$resp" "$SECRET_FILE" > "$STATE_DIR/session" <<'PY' || die "unexpected redeem response"
import json, sys
r = json.loads(sys.argv[1])
open(sys.argv[2], "w").write(r["runner_secret"] + "\n")
print("::add-mask::" + r["runner_secret"])
print("SESSION=" + r["session_id"])
print("RELAY_URL=" + r["relay_url"])
PY
grep '^::add-mask::' "$STATE_DIR/session" || true
SESSION=$(sed -n 's/^SESSION=//p' "$STATE_DIR/session"); RELAY_URL=$(sed -n 's/^RELAY_URL=//p' "$STATE_DIR/session")
[ -n "$SESSION" ] && [ -n "$RELAY_URL" ] || die "the relay did not return a session"
chmod 600 "$SECRET_FILE"; chown root:root "$SECRET_FILE" 2>/dev/null || true

# 2. Lock the network down, then start the tunnel OUTSIDE the namespace (it is the only process with a route out).
"$LOCKDOWN" up "$WORKLOAD_PORT"
LOG="$STATE_DIR/tunnel.log"; : > "$LOG"; chmod 600 "$LOG"
env -i PATH="$PATH" HOME="${HOME:-/root}" ${EXTRA_ENV[@]+"${EXTRA_ENV[@]}"} \
  VYOMI_WORKLOAD_HOST="$WORKLOAD_HOST" VYOMI_WORKLOAD_PORT="$WORKLOAD_PORT" RELAY_PORT="$CONTROL_PORT" RELAY_HOST=127.0.0.1 \
  VYOMI_PACK_RELAY="$RELAY_URL" VYOMI_PACK_SESSION="$SESSION" VYOMI_PACK_SECRET_FILE="$SECRET_FILE" \
  ${SETSID:-} nohup "${TUNNEL[@]}" >> "$LOG" 2>&1 &
echo $! > "$STATE_DIR/tunnel.pid"
TPID=$(cat "$STATE_DIR/tunnel.pid")

waitfor() {   # waitfor <pattern> <seconds> <what>
  local i=0
  while ! grep -q -- "$1" "$LOG"; do
    kill -0 "$TPID" 2>/dev/null || { sed 's/^/tunnel: /' "$LOG" >&2; die "the tunnel exited before $3"; }
    i=$((i + 1)); [ "$i" -le $(($2 * 4)) ] || { sed 's/^/tunnel: /' "$LOG" >&2; die "timed out waiting for $3"; }
    sleep 0.25
  done
}
waitfor "pack link up" "$LINK_WAIT" "the relay link came up"
echo "relay link up; waiting for the Nano tab (keep it open in your browser)"
waitfor "peer tab up" "$TAB_WAIT" "the Nano tab connected"
echo "Nano tab connected"

# 3. Prove the lockdown before any user code runs.
"$LOCKDOWN" selfcheck
echo "agent ready: session $SESSION, workload port $WORKLOAD_PORT"
