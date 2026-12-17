#!/usr/bin/env bash
# Restart the complete SafeGuard SBX stack after the cloud sandbox resumes.
#   deploy/sbx_restart.sh [SANDBOX] [--clear-cameras]
set -euo pipefail

# Respect the user's manual cloud shutdown before commands that can resume a sandbox.
SG_STOP_MARKER="${XDG_CONFIG_HOME:-$HOME/.config}/safeguard/cloud-stopped.json"
if [ -f "$SG_STOP_MARKER" ]; then
  echo "SafeGuard cloud sengaja dihentikan. Skrip diblokir agar SBX tidak bangun. Aktifkan kembali hanya atas permintaan pengguna." >&2
  exit 3
fi

NAME=safeguard-unified-16
CLEAR=""
for arg in "$@"; do
  case "$arg" in
    --clear-cameras) CLEAR="rm -f state/cameras.json;" ;;
    -*) echo "unknown option: $arg" >&2; exit 2 ;;
    *) NAME="$arg" ;;
  esac
done
case "$NAME" in safeguard-*) ;; *) echo "refusing non-project sandbox: $NAME" >&2; exit 2 ;; esac
DEST=/home/agent/workspace/yolo

sbx --cloud exec "$NAME" bash -lc "cd $DEST && $CLEAR \
  SG_WORKER_POLL_S=0.25 .backend-venv/bin/python deploy/start_unified.py --yolo --worker"

for port in 8000 8080; do
  sbx --cloud --no-input port publish "$NAME" "$port" >/dev/null 2>&1 || true
done
readarray -t URLS < <(sbx --cloud inspect "$NAME" --format json | python3 -c '
import json,sys
d=json.load(sys.stdin)
p={x["port"]:x["url"] for x in d.get("ports",[])}
print(p.get(8000,"")); print(p.get(8080,""))
')
API_URL=${URLS[0]:-}
YOLO_URL=${URLS[1]:-}
[ -n "$API_URL" ] && [ -n "$YOLO_URL" ] || { echo "published API/YOLO URL not found" >&2; exit 1; }
echo "$YOLO_URL" > "$(dirname "$0")/public_url.txt"
echo "backend health:"
curl -fsS -m 15 "$API_URL/health/live"; echo
echo "YOLO health:"
curl -fsS -m 15 "$YOLO_URL/health"; echo
echo "API: $API_URL"
echo "viewer: $YOLO_URL/"
