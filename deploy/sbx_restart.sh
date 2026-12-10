#!/usr/bin/env bash
# Restart only the stream server (e.g. after the sandbox was stopped and resumed).
#   deploy/sbx_restart.sh [SANDBOX] [--clear-cameras]
# --clear-cameras forgets saved per-camera settings (mode, fps, resolution).
set -euo pipefail
NAME=yolo-stream
CLEAR=""
for arg in "$@"; do
  case "$arg" in
    --clear-cameras) CLEAR="rm -f state/cameras.json;" ;;
    *) NAME="$arg" ;;
  esac
done
DEST=/home/agent/workspace/yolo
sbx --cloud exec "$NAME" bash -lc "cd $DEST && $CLEAR \
  if [ -f server.pid ] && kill -0 \$(cat server.pid) 2>/dev/null; then kill \$(cat server.pid); sleep 2; fi; \
  set -a && . ./stream.env && set +a && export YOLO_CONFIG_DIR=/tmp/Ultralytics && cd server && \
  { setsid nohup ../.venv/bin/python app.py >> ../server.log 2>&1 < /dev/null & echo \$! > ../server.pid; }; \
  sleep 8; tail -n 2 ../server.log" 2>&1 | grep -v -E 'RunExecSession|try: sbx' || true
sbx --cloud --no-input port publish "$NAME" 8080 >/dev/null 2>&1 || true
URL=$(sbx --cloud inspect "$NAME" --format json | python3 -c 'import json,sys; print(next(p["url"] for p in json.load(sys.stdin)["ports"] if p["port"] == 8080))')
echo "$URL" > "$(dirname "$0")/public_url.txt"
curl -s -m 15 "$URL/health"; echo
echo "viewer: $URL/"
