#!/usr/bin/env bash
# Follow-up runs after the suite:
# - repeat the best layouts and try 16 workers x 1 thread (run-to-run spread)
# - camera-rate runs where each camera may keep 4 frames in flight, so the
#   CPU, not the per-camera in-flight cap, sets the limit
set -u
cd "$(dirname "$0")/.."
export YOLO_CONFIG_DIR=/tmp/Ultralytics
py=.venv/bin/python
run() { "$py" bench/capacity.py "$@" 2>&1 | grep -E '^(closed|open) ' ; }
for b in pt ov; do
  run closed --backend "$b" --workers 8 --threads 2 --duration 15
  run closed --backend "$b" --workers 16 --threads 1 --duration 15
done
for b in pt ov; do
  for rate in 10 15 18 20; do
    run open --backend "$b" --workers 8 --threads 2 --rate "$rate" --inflight 4 --duration 25
  done
done
echo EXTRA-DONE
