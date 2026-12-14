#!/usr/bin/env bash
# Deploy or update the stream server in a Docker cloud sandbox and print its URL.
#   deploy/sbx_deploy.sh [SANDBOX]        (default: safeguard-infer-1)
# Only sandboxes named safeguard-* are project sandboxes; never point this at another one.
# The sandbox must exist; see README.md for the create command.
# Secrets live in deploy/secrets.env (created on first run, never printed).
set -euo pipefail

# Respect the user's manual cloud shutdown before commands that can resume a sandbox.
SG_STOP_MARKER="${XDG_CONFIG_HOME:-$HOME/.config}/safeguard/cloud-stopped.json"
if [ -f "$SG_STOP_MARKER" ]; then
  echo "SafeGuard cloud sengaja dihentikan. Skrip diblokir agar SBX tidak bangun. Aktifkan kembali hanya atas permintaan pengguna." >&2
  exit 3
fi

cd "$(dirname "$0")/.."
NAME=${1:-safeguard-infer-1}
case "$NAME" in safeguard-*|yolo-stream*) ;; *) echo "refusing: $NAME is not a project sandbox" >&2; exit 1;; esac
SECRETS=deploy/secrets.env
DEST=/home/agent/workspace/yolo

if [ ! -f "$SECRETS" ]; then
  (umask 077; python3 - > "$SECRETS" <<'EOF'
import secrets
print('CAMERA_TOKEN=' + secrets.token_urlsafe(24))
print('VIEW_PASSWORD=' + secrets.token_urlsafe(9))
EOF
  )
  echo "created $SECRETS"
fi
if ! grep -q '^SBX_ADMIN_TOKEN=' "$SECRETS"; then  # model/profile admin API (SGSM, STB)
  python3 -c "import secrets; print('SBX_ADMIN_TOKEN=' + secrets.token_urlsafe(32))" >> "$SECRETS"
  echo "added SBX_ADMIN_TOKEN to $SECRETS"
fi

quiet() { grep -v -E 'RunExecSession|try: sbx' || true; }
run() { sbx --cloud exec "$NAME" bash -lc "$1" 2>&1 | quiet; }

echo "== upload"
# Copying a directory onto an existing one nests it (server/server), so
# remove the old copies first. Models exported in the sandbox stay.
run "mkdir -p $DEST/models && cd $DEST && rm -rf server bench tools samples"
for item in server bench tools samples models/best.pt models/yolov8n.pt models/v3.pt models/v1.pt; do
  [ -e "./$item" ] || { echo "skip $item (missing)"; continue; }
  sbx --cloud cp "./$item" "$NAME:$DEST/$item" 2>&1 | tail -n 1
done
# Only the server's own secrets go to the sandbox (secrets.env also holds the STB AP password).
SERVER_ENV=$(mktemp); trap 'rm -f "$SERVER_ENV"' EXIT
(umask 077; { grep -E '^(CAMERA_TOKEN|VIEW_PASSWORD|SBX_ADMIN_TOKEN)=' "$SECRETS"
  printf 'DEFAULT_PROFILE=v3\nAUTO_MAX_FPS=15\nFPS_MAX=20\nINFLIGHT_PER_CAMERA=3\nWORKERS=8\nTHREADS=2\nCAPACITY_TARGET=0.9\n'; } > "$SERVER_ENV")
sbx --cloud cp "$SERVER_ENV" "$NAME:$DEST/stream.env" 2>&1 | tail -n 1

echo "== python packages and models"
run "cd $DEST && chmod 600 stream.env && { [ -x .venv/bin/python ] || bash bench/setup.sh; } \
  && uv pip install --python .venv/bin/python --quiet aiohttp \
  && export YOLO_CONFIG_DIR=/tmp/Ultralytics && { .venv/bin/python bench/capacity.py prepare | grep -E '^exported' || true; } \
  && .venv/bin/python server/prepare_models.py 2>&1 | grep -E '^(model|skip|profiles)'"

echo "== restart server"
# A PID file, not pkill -f: the pattern would also match this exec's own shell.
run "cd $DEST && if [ -f server.pid ] && kill -0 \$(cat server.pid) 2>/dev/null; then kill \$(cat server.pid); sleep 2; fi; \
  set -a && . ./stream.env && set +a && export YOLO_CONFIG_DIR=/tmp/Ultralytics && cd server && \
  { setsid nohup ../.venv/bin/python app.py >> ../server.log 2>&1 < /dev/null & echo \$! > ../server.pid; }; \
  sleep 4; tail -n 3 ../server.log"

echo "== public URL"
if ! sbx --cloud port ls "$NAME" 2>/dev/null | grep -q '8080'; then
  sbx --cloud --no-input port publish "$NAME" 8080 2>&1 | tail -n 1
fi
URL=$(sbx --cloud inspect "$NAME" --format json | python3 -c 'import json,sys; print(next(p["url"] for p in json.load(sys.stdin)["ports"] if p["port"] == 8080))')
echo "$URL" > deploy/public_url.txt  # read by tools/esp_config.py
echo "viewer:  $URL/"
echo "cameras: ${URL/https:/wss:}/ws/camera"
echo "password and camera token: $SECRETS"
