#!/usr/bin/env bash
# make-style runner for the security differential harness.   tools/security_diff/run.sh <target> [args]
#   test                 offline unit tests (no network, no containers)
#   inproc [--repo DIR]  start the in-process router shim on a free port, run every case on it, stop the shim (mine only), write a report
#   live URL             run every case on an already running appliance (VYOMI_DIFF_GCP_PROJECT=vyomi-project, VYOMI_DIFF_AZURE_KV_MODE=path for Docker)
#   real URL             like live, plus the real non-prod accounts (needs --real env: see __main__.py); read-only unless a case declares lifecycle
#   cases                list case ids
# Output: $OUT_DIR (default ./security-diff-out)/report.json and report.md (per-service grade suggestions at the end of the table).
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT_DIR="${OUT_DIR:-./security-diff-out}"; mkdir -p "$OUT_DIR"
PY="${PYTHON:-python3}"
run() { "$PY" -m tools.security_diff --out "$OUT_DIR/report.json" --md "$OUT_DIR/report.md" "$@" >/dev/null || echo "(some Vyomi expectations failed: see the report)"; echo "report: $OUT_DIR/report.md"; "$PY" - "$OUT_DIR/report.json" <<'PYEOF'
import json, sys
r = json.load(open(sys.argv[1])); s = r["summary"]
print("cases %d, vyomi ok %d, real runs %d, grades %s" % (s["cases"], s["vyomi_ok"], s["real_ran"], s["grades"]))
for g in r["service_grades"]:
    print("  %-6s %-16s %-10s %d/%d vyomi ok" % (g["cloud"], g["service"], g["grade"], g["vyomi_ok"], g["cases"]))
PYEOF
}
case "${1:-}" in
  test)  "$PY" -m pytest tests/test_security_diff.py tests/test_security_diff_rest.py -q ;;
  cases) "$PY" -c "from tools.security_diff import cases; [print(c['id']) for c in cases.load(['tools/security_diff/cases'])]" ;;
  inproc)
    shift; PORT=$("$PY" -c "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])")
    "$PY" -m tools.security_diff.inproc_server --port "$PORT" "$@" >"$OUT_DIR/shim.log" 2>&1 & SHIM=$!
    trap 'kill $SHIM 2>/dev/null || true' EXIT
    for _ in $(seq 1 40); do curl -s -m1 "http://127.0.0.1:$PORT/" >/dev/null 2>&1 && break; sleep 0.5; done
    run --vyomi-endpoint "http://127.0.0.1:$PORT" ;;
  live)  shift; URL="${1:?url}"; shift; run --vyomi-endpoint "$URL" "$@" ;;
  real)  shift; URL="${1:?url}"; shift; run --vyomi-endpoint "$URL" --real "$@" ;;
  *) sed -n '2,9p' "$0"; exit 2 ;;
esac
