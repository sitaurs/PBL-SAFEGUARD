#!/usr/bin/env bash
# Lifecycle for SafeGuard API + WhatsApp worker inside the sbx sandbox (next to YOLO :8080).
# No docker compose / DinD. Run INSIDE the sandbox, from the backend directory
# (default /home/agent/workspace/backend, outside yolo/ which sbx_deploy.sh wipes).
#   ./scripts/backend.sh start|stop|restart|status|check
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${SG_PORT:-8000}"
PY="${PYTHON:-python3}"
[ "$PORT" = "8080" ] && { echo "port 8080 milik YOLO"; exit 2; }
# Configuration is read by the Python processes themselves (environment first, then ./.env or $SG_ENV_FILE);
# this script does not source .env, so values are never echoed or exported by the shell.
if [ -f .env ]; then
  [ "$(stat -c %a .env)" = "600" ] || { echo ".env harus mode 600"; exit 2; }
fi

alive() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }

start() {
  "$PY" -m alembic upgrade head
  if ! alive api.pid; then
    nohup "$PY" -m uvicorn safeguard.main:app --host 0.0.0.0 --port "$PORT" --workers 1 >> api.log 2>&1 &
    echo $! > api.pid
  fi
  if ! alive worker.pid; then
    nohup "$PY" -m safeguard.worker >> worker.log 2>&1 &
    echo $! > worker.pid
  fi
  for _ in $(seq 60); do
    curl -fsS "http://127.0.0.1:$PORT/health/live" >/dev/null 2>&1 && { echo "API siap di :$PORT"; return 0; }
    sleep 1
  done
  echo "API tidak sehat dalam 60 s"; stop; exit 1
}

stop() {
  for f in api.pid worker.pid; do
    if alive "$f"; then kill "$(cat "$f")"; fi
    rm -f "$f"
  done
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) for f in api.pid worker.pid; do alive "$f" && echo "$f hidup" || echo "$f mati"; done ;;
  check) "$PY" -m safeguard.cli check ;;
  *) echo "pakai: $0 start|stop|restart|status|check"; exit 2 ;;
esac
