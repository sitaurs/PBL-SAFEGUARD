SafeGuard app preview overlay
============================

Status: prepared and tested locally; NOT deployed to STB because
192.168.2.105:22 was unreachable during this change.

bridge.py preserves the existing STB journal uploader and adds a preview
overlay. It selects the latest inference result no older than 3 seconds,
retrieves that exact frame from the relay archive, verifies seq/timestamp/size,
and renders person/helmet/vest boxes with confidence. No held engine tracks
are used as drawing coordinates. Coordinates are not copied onto newer frames.

If an exact detection frame is unavailable, the current raw camera preview is
shown with DETECTION UNAVAILABLE. A valid result with zero objects shows zero
boxes. Preview is uploaded at <=1 FPS using the existing endpoint, multipart
fields, timestamp, and gateway bearer authentication. Existing authorization,
TTL, ETag and Android JPEG handling remain applicable. This adds no incident
or WhatsApp messages. The preview EXIF marker differs from evidence markers.

Run local checks from the repository root:
  .venv\Scripts\python.exe bridge/preview_selftest.py

After STB connectivity returns:
- Read the current /opt/safeguard-bridge/bridge.py and compare it with the
  version being installed before applying changes.
  Merge any newer STB changes instead of overwriting them.
- Back up existing code. Install bridge.py and install
  preview_overlay.py alongside it in /opt/safeguard-bridge/.
- Preserve bridge.env, gateway token, journal database and the systemd unit.
- Run the checks on Linux and restart only safeguard-bridge.service.
- Verify actual annotated JPEG from /api/v1/cameras/{id}/preview over HTTPS,
  including freshness and authorization, then confirm its display in Android.

Pillow is already an STB dependency in requirements/stb.txt. No endpoint or
OpenAPI schema change is required. The renderer only visualizes YOLO output;
a bounding box does not establish that a model prediction is correct.
