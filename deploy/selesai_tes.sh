#!/usr/bin/env bash
# End of a test day: stop recording, pause the STB -> sbx link (the STB then never wakes the
# sandbox), stop the sandbox (billing stops; nothing is deleted).
#   bash deploy/selesai_tes.sh
# STB login: STB_PASS in the environment, or type it when asked.
set -euo pipefail
cd "$(dirname "$0")/.."
NAME=${SBX_NAME:-safeguard-infer-1}
STB=${STB_HOST:-root@192.168.2.100}
case "$NAME" in safeguard-*) ;; *) echo "menolak: $NAME bukan sandbox proyek" >&2; exit 1;; esac
SOCK_DIR=$(mktemp -d); trap 'rm -rf "$SOCK_DIR"' EXIT
if [ -n "${STB_PASS:-}" ]; then
  printf '#!/bin/sh\nprintf "%%s\\n" "$STB_PASS"\n' > "$SOCK_DIR/askpass"; chmod 700 "$SOCK_DIR/askpass"
  export SSH_ASKPASS="$SOCK_DIR/askpass" SSH_ASKPASS_REQUIRE=force STB_PASS
fi
echo "== STB: hentikan rekaman, jeda link sbx"
if ssh -o ConnectTimeout=8 "$STB" "curl -s -X POST -H 'Content-Type: application/json' -d '{\"on\": false}' 127.0.0.1:8082/record >/dev/null || true; \
    sed -i 's/^SBX_URL=/SBX_URL_PAUSED=/' /opt/relay/relay.env && systemctl restart flint-relay && sleep 2 && \
    grep -c '^SBX_URL_PAUSED=' /opt/relay/relay.env | sed 's/^/  link dijeda (baris: /; s/$/)/'; ls /opt/engine/sessions 2>/dev/null | tail -n 5 | sed 's/^/  rekaman: /'"; then
  :
else
  echo "  STB tidak bisa dihubungi: link belum dijeda. Jeda dari SGSM -> Inferensi & model sebelum sandbox dinyalakan lagi."
fi
echo "== sandbox: berhenti"
sbx --cloud stop "$NAME" < /dev/null 2>&1 | tail -n 2
sbx --cloud ls < /dev/null 2>&1 | grep -w "$NAME" || true
echo "Rekaman sesi tetap di STB (/opt/engine/sessions), unduh dari SGSM -> Insiden & APD."
