#!/bin/sh
# Vyomi security pack: Google Cloud Shell variant.   curl -fsSL <portal>/pack/cloudshell.sh | sh -s -- <code> <relay_base>
#
#   NO NETWORK LOCKDOWN ON CLOUD SHELL. Guardrails apply only to calls that use the endpoint this script pins. Anything that talks to the
#   internet directly is NOT guarded. This script makes no enforcement claim and the product must not make one for Cloud Shell.
#
# Redeems the pairing code, starts vyomi-tunnel on 127.0.0.1 dialling out to the portal relay, then opens a new shell with the simulator
# endpoints pinned to it. It refuses to continue if application default credentials are configured in this shell.
set -eu

TUNNEL_VERSION="1.5.0"   # keep in step with agent.sh
code=${1:-}; relay_base=${2:-https://vyomi.cloud}   # the portal's paste command passes the code only
[ -n "$code" ] || { echo "usage: cloudshell.sh <pairing_code> <relay_base>" >&2; exit 2; }
relay_base=${relay_base%/}
case "$relay_base" in https://*) ;; *) echo "cloudshell.sh: relay_base must be https://" >&2; exit 1 ;; esac
case "$code" in *[!0-9A-Za-z]*|"") echo "cloudshell.sh: the pairing code looks wrong" >&2; exit 1 ;; esac

if [ -n "${GOOGLE_APPLICATION_CREDENTIALS:-}" ]; then
  echo "cloudshell.sh: GOOGLE_APPLICATION_CREDENTIALS is set. Unset it (and use a project with nothing real in it), then run this again." >&2
  exit 1
fi
command -v node >/dev/null 2>&1 || { echo "cloudshell.sh: node is required (Cloud Shell has it)" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "cloudshell.sh: python3 is required" >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { echo "cloudshell.sh: curl is required" >&2; exit 1; }

DIR=${VYOMI_PACK_DIR:-$HOME/.vyomi-pack}
PORT=${VYOMI_PACK_WORKLOAD_PORT:-8091}
mkdir -p "$DIR"; chmod 700 "$DIR"; umask 077

body=$(python3 -c 'import json,sys;print(json.dumps({"code":sys.argv[1]}))' "$code")
resp=$(curl -fsS --max-time 30 -X POST -H 'content-type: application/json' --data "$body" "$relay_base/api/pack/relay/redeem") || {
  echo "cloudshell.sh: the relay refused the pairing code (used, expired, or the kill switch is on)" >&2; exit 1; }
printf '%s' "$resp" | python3 -c '
import json, sys
r = json.load(sys.stdin)
open(sys.argv[1] + "/secret", "w").write(r["runner_secret"] + "\n")
open(sys.argv[1] + "/session", "w").write(r["session_id"] + "\n" + r["relay_url"] + "\n")' "$DIR" || { echo "cloudshell.sh: unexpected redeem response" >&2; exit 1; }
chmod 600 "$DIR/secret"
SESSION=$(sed -n 1p "$DIR/session"); RELAY_URL=$(sed -n 2p "$DIR/session")

npm i --prefix "$DIR/npm" "vyomi-tunnel@$TUNNEL_VERSION" "ws@8" >/dev/null 2>&1 || { echo "cloudshell.sh: npm install of vyomi-tunnel@$TUNNEL_VERSION failed" >&2; exit 1; }
VYOMI_WORKLOAD_HOST=127.0.0.1 VYOMI_WORKLOAD_PORT="$PORT" RELAY_PORT=8090 RELAY_HOST=127.0.0.1 \
VYOMI_PACK_RELAY="$RELAY_URL" VYOMI_PACK_SESSION="$SESSION" VYOMI_PACK_SECRET_FILE="$DIR/secret" \
  nohup node "$DIR/npm/node_modules/vyomi-tunnel/bin/vyomi-tunnel.mjs" >"$DIR/tunnel.log" 2>&1 &
echo $! > "$DIR/tunnel.pid"
i=0
until grep -q "peer tab up" "$DIR/tunnel.log" 2>/dev/null; do
  kill -0 "$(cat "$DIR/tunnel.pid")" 2>/dev/null || { cat "$DIR/tunnel.log" >&2; echo "cloudshell.sh: the tunnel exited" >&2; exit 1; }
  i=$((i + 1)); [ "$i" -le 720 ] || { cat "$DIR/tunnel.log" >&2; echo "cloudshell.sh: timed out waiting for the Nano tab (keep it open)" >&2; exit 1; }
  sleep 0.25
done

EP="http://127.0.0.1:$PORT"
echo "NO NETWORK LOCKDOWN on Cloud Shell: guardrails apply to calls that use this endpoint only ($EP)."
echo "Opening a shell with the endpoints pinned. Type 'exit' to leave; the tunnel keeps running until you run: kill \$(cat $DIR/tunnel.pid)"
# A fresh gcloud config dir for the child shell: it has no account and no application default credentials from your own login.
exec env AWS_ENDPOINT_URL="$EP" AWS_ACCESS_KEY_ID=AKIAVYOMIPACKDUMMY AWS_SECRET_ACCESS_KEY=vyomi-pack-dummy-secret AWS_DEFAULT_REGION=us-east-1 \
  CLOUDSDK_CONFIG="$DIR/gcloud" CLOUDSDK_API_ENDPOINT_OVERRIDES_STORAGE="$EP/" CLOUDSDK_AUTH_DISABLE_CREDENTIALS=true CLOUDSDK_CORE_PROJECT=vyomi-pack \
  STORAGE_EMULATOR_HOST="$EP" VYOMI_ENDPOINT="$EP" PS1='(vyomi-pack) \w $ ' "${SHELL:-/bin/bash}" -i
