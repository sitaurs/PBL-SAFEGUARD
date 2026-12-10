#!/usr/bin/env bash
# Install the CPU-only YOLO stack inside the cloud sandbox.
# Needs egress to pypi.org, files.pythonhosted.org and download.pytorch.org.
set -euo pipefail
cd "$(dirname "$0")/.."
uv --version  # the sandbox image ships uv; uv honours the proxy CA in SSL_CERT_FILE
uv venv --clear --python 3.12 .venv || uv venv --clear --python python3 .venv
. .venv/bin/activate
uv pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision
# opencv-python (GUI build) needs libGL; use the headless build instead.
# 8.4.55 = the version the Roboflow-trained YOLO11s weights (models/v3.pt, v1.pt) were saved with
uv pip install --no-deps ultralytics==8.4.55 || uv pip install --no-deps ultralytics==8.4.46
uv pip install ultralytics-thop numpy matplotlib opencv-python-headless pillow pyyaml requests scipy psutil polars openvino
python - <<'EOF'
import cv2, openvino, torch, ultralytics
print('torch', torch.__version__, 'threads', torch.get_num_threads())
print('ultralytics', ultralytics.__version__, 'openvino', openvino.__version__, 'cv2', cv2.__version__)
EOF
