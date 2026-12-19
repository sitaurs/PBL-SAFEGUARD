#!/usr/bin/env bash
# Prepare a test day in one go: sandbox -> YOLO server -> STB (new sandbox address, latest SGSM /
# gateway / engine code) -> self-tests -> live check. Safe to run again (each step skips what is done).
#
#   bash deploy/hari_tes.sh            full run (creates the sandbox if missing: starts billing)
#   bash deploy/hari_tes.sh --cek      only check laptop, STB and sbx; changes nothing
#   bash deploy/hari_tes.sh --stb      only update the STB (sandbox already deployed)
#
# STB login: set STB_PASS in the environment (never written to a file), or type it when asked.
# End of the day: bash deploy/selesai_tes.sh  (pauses the link and stops the sandbox).
set -euo pipefail

# Respect the user's manual cloud shutdown before commands that can resume a sandbox.
SG_STOP_MARKER="${XDG_CONFIG_HOME:-$HOME/.config}/safeguard/cloud-stopped.json"
if [ -f "$SG_STOP_MARKER" ]; then
  echo "SafeGuard cloud sengaja dihentikan. Skrip diblokir agar SBX tidak bangun. Aktifkan kembali hanya atas permintaan pengguna." >&2
  exit 3
fi

cd "$(dirname "$0")/.."
NAME=${SBX_NAME:-safeguard-infer-1}
STB=${STB_HOST:-root@192.168.2.100}
STB_IP=${STB#*@}
SECRETS=deploy/secrets.env
MODE=${1:-full}
case "$NAME" in safeguard-*) ;; *) echo "menolak: $NAME bukan sandbox proyek (harus safeguard-*)" >&2; exit 1;; esac

ok() { printf '  \033[32mOK\033[0m  %s\n' "$*"; }
bad() { printf '  \033[31mGAGAL\033[0m  %s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }

# ---------------------------------------------------------------- ssh to the STB (one login per run)
SOCK_DIR=$(mktemp -d); trap 'ssh -o ControlPath="$SOCK_DIR/s" -O exit "$STB" >/dev/null 2>&1 || true; rm -rf "$SOCK_DIR"' EXIT
SSH_OPTS=(-o ControlPath="$SOCK_DIR/s" -o ControlMaster=auto -o ControlPersist=600 -o ConnectTimeout=8
          -o StrictHostKeyChecking=accept-new)
if [ -n "${STB_PASS:-}" ]; then
  printf '#!/bin/sh\nprintf "%%s\\n" "$STB_PASS"\n' > "$SOCK_DIR/askpass"; chmod 700 "$SOCK_DIR/askpass"
  export SSH_ASKPASS="$SOCK_DIR/askpass" SSH_ASKPASS_REQUIRE=force STB_PASS
fi
stb() { ssh "${SSH_OPTS[@]}" "$STB" "$@"; }

# ---------------------------------------------------------------- checks
step "Cek laptop, STB, sbx"
[ -f "$SECRETS" ] && ok "deploy/secrets.env ada" || { bad "deploy/secrets.env tidak ada"; exit 1; }
for m in best yolov8n v3 v1; do [ -f "models/$m.pt" ] || { bad "models/$m.pt tidak ada"; exit 1; }; done
ok "4 model ada di laptop"
STB_OK=0
if ping -c 1 -W 2 "$STB_IP" >/dev/null 2>&1; then
  if stb true 2>/dev/null; then STB_OK=1; ok "STB $STB_IP bisa di-SSH"; else bad "STB menjawab ping tapi SSH gagal (password?)"; fi
else
  bad "STB $STB_IP tidak menjawab: nyalakan STB dan sambungkan laptop ke Wi-Fi yang sama (Server)"
fi
DIAG=$(timeout 60 sbx diagnose 2>&1 < /dev/null || true)  # captured: grep -q on a pipe breaks under pipefail
if grep -q 'Daemon — not reachable' <<< "$DIAG"; then
  if [ "$MODE" = "--cek" ]; then bad "daemon sbx di laptop belum jalan (dinyalakan saat run penuh; kebijakan jaringan sbx baru bisa dicek setelah itu)"
  else nohup sbx daemon start > /tmp/sbx-daemon.log 2>&1 < /dev/null & sleep 10; ok "daemon sbx dinyalakan"
    DIAG=$(timeout 60 sbx diagnose 2>&1 < /dev/null || true); fi
fi
SBX_LIST=$(sbx --cloud ls 2>&1 < /dev/null || true)
if grep -qw "$NAME" <<< "$SBX_LIST"; then ok "sandbox $NAME ada: $(grep -w "$NAME" <<< "$SBX_LIST" | tr -s ' ' | cut -c1-80)"
else ok "sandbox $NAME belum ada (akan dibuat)"; fi
if grep -q 'Global network policy — not initialized' <<< "$DIAG"; then
  ok "kebijakan jaringan global sbx belum diatur (tidak menghalangi: sandbox proyek memakai --allow-network sendiri)"
fi
[ "$MODE" = "--cek" ] && { echo; echo "Selesai cek (tidak ada yang diubah)."; exit 0; }
[ "$STB_OK" = 1 ] || { echo "STB belum siap, berhenti."; exit 1; }

# ---------------------------------------------------------------- sandbox + YOLO server
if [ "$MODE" != "--stb" ]; then
  if ! grep -qw "$NAME" <<< "$SBX_LIST"; then
    step "Buat sandbox $NAME (xl 16 vCPU / 32 GB, mati sendiri setelah 23 jam)"
    sbx --cloud --no-input create --name "$NAME" --cpus 16 --memory 32g --platform linux/amd64 --ttl 23h \
      --on-timeout stop \
      --allow-network pypi.org:443 --allow-network files.pythonhosted.org:443 \
      --allow-network download.pytorch.org:443 --allow-network download-r2.pytorch.org:443 \
      --allow-network github.com:443 --allow-network objects.githubusercontent.com:443 \
      --allow-network release-assets.githubusercontent.com:443 shell < /dev/null 2>&1 | tail -n 3
  fi
  step "Pasang server YOLO di sandbox (pertama kali ±5–10 menit: torch, ultralytics, ekspor OpenVINO)"
  bash deploy/sbx_deploy.sh "$NAME"
fi
URL=$(sbx --cloud inspect "$NAME" --format json < /dev/null | python3 -c 'import json,sys; print(next(p["url"] for p in json.load(sys.stdin)["ports"] if p["port"] == 8080))')
SBX_ID=$(sbx --cloud inspect "$NAME" --format json < /dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("id", ""))')
echo "$URL" > deploy/public_url.txt
step "Tunggu server YOLO siap"
for i in $(seq 1 60); do
  H=$(curl -s -m 10 "$URL/health" || true)
  if echo "$H" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("pool_ready") else 1)' 2>/dev/null; then
    ok "server siap: $(echo "$H" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("profil", d["profiles_loaded"], "default", d["default_profile"])')"
    break
  fi
  [ "$i" = 60 ] && { bad "server belum siap setelah 5 menit; lihat: sbx --cloud exec $NAME tail -n 30 /home/agent/workspace/yolo/server.log"; exit 1; }
  sleep 5
done

# ---------------------------------------------------------------- STB: code + new sandbox address
step "Perbarui STB (cadangan dulu)"
TS=$(date +%Y%m%d-%H%M%S)
stb "tar czf /opt/stb-bak-$TS.tgz --exclude=sgsm.db --exclude=engine.db --exclude=sessions -C /opt sgsm engine relay 2>/dev/null; ls -la /opt/stb-bak-$TS.tgz | awk '{print \"  cadangan\", \$9, \$5, \"byte\"}'"
tar czf - -C sgsm app.py pipeline.py monitor.py store.py selftest.py static | stb "tar xzf - -C /opt/sgsm"
tar czf - -C engine assoc.py core.py tracker.py temporal.py service.py backend_journal.py replay.py engine_selftest.py temporal_selftest.py \
  | stb "mkdir -p /opt/engine && tar xzf - -C /opt/engine"
stb "python3 -c 'from PIL import Image' 2>/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-pil"
tar czf - -C relay relay.py nodes.py inference.py publisher.py image_enhance.py frame_archive.py alarm_mode.py | stb "tar xzf - -C /opt/relay"
ok "kode SGSM, engine, gateway terkirim"
# Secrets go through stdin as JSON, never on a command line or in the output.
stb "cat > /tmp/sg_env_update.py" <<'EOF'
import json, os, sys
want = json.loads(sys.stdin.read())
for path, values in ((sys.argv[1], want['relay']), (sys.argv[2], want['sgsm'])):
    lines = open(path).read().splitlines()
    out, seen = [], set()
    for line in lines:
        key = line.split('=', 1)[0].strip()
        if key == 'SBX_URL_PAUSED' and 'SBX_URL' in values:
            key = 'SBX_URL'  # the link was paused: activate it with the new address
        if key in values:
            if key in seen:
                continue
            out.append(f'{key}={values[key]}')
            seen.add(key)
        else:
            out.append(line)
    out += [f'{k}={v}' for k, v in values.items() if k not in seen]
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        f.write('\n'.join(out) + '\n')
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    print('  diperbarui', path, sorted(values))
EOF
python3 - "$SECRETS" "$URL" "$SBX_ID" <<'EOF' | stb "python3 /tmp/sg_env_update.py /opt/relay/relay.env /opt/sgsm/sgsm.env; rm -f /tmp/sg_env_update.py"
import json, sys
secrets = dict(l.strip().split('=', 1) for l in open(sys.argv[1]) if '=' in l and not l.startswith('#'))
url = sys.argv[2].replace('https://', 'wss://').rstrip('/') + '/ws/camera'
print(json.dumps({'relay': {'SBX_URL': url, 'SBX_TOKEN': secrets['CAMERA_TOKEN']},
                  'sgsm': {'SBX_ADMIN_TOKEN': secrets['SBX_ADMIN_TOKEN'], 'SGSM_SBX_ID': sys.argv[3]}}))
EOF
stb "systemctl daemon-reload; systemctl restart flint-relay sgsm safeguard-engine; sleep 4; for s in flint-relay sgsm safeguard-engine stb-status; do printf '  %-17s %s\n' \$s \$(systemctl is-active \$s); done"

step "Self-test di STB (±2 menit)"
stb "cd /opt/sgsm && timeout 200 python3 selftest.py 2>&1 | grep -E '^(FAIL|RESULT)' | sed 's/^/  sgsm:   /'; \
     cd /opt/engine && timeout 150 python3 engine_selftest.py 2>&1 | grep -E '^(FAIL|RESULT)' | sed 's/^/  engine: /'"

step "Cek kamera lewat STB (tunggu 25 detik)"
sleep 25
stb "python3 - <<'PY'
import json, urllib.request
d = json.load(urllib.request.urlopen('http://127.0.0.1:8081/stats', timeout=5))
cams = d.get('cameras') or []
cams = list(cams.values()) if isinstance(cams, dict) else cams
if not cams:
    print('  belum ada node tersambung ke STB (nyalakan node, tunggu ±30 detik, lalu cek SGSM)')
for c in cams:
    i = c.get('infer') or {}
    print('  %-6s %-7s fw %-6s %4s fps masuk | link sbx %-5s hasil %s | STB->hasil p50 %s ms' % (
        c.get('id'), c.get('sensor') or '?', c.get('fw'), c.get('fps'), i.get('state'), i.get('results'), i.get('e2e_ms_p50')))
try:
    e = json.load(urllib.request.urlopen('http://127.0.0.1:8082/state', timeout=5))
    print('  engine: setelan versi', e.get('settings_version'), '| buzzer', 'aktif' if e.get('alarms') else 'uji kering',
          '| kamera', ', '.join('%s %s %s fps' % (k, v['mode'], v['fps']) for k, v in e['cameras'].items()) or '-')
except Exception as error:
    print('  engine tidak menjawab:', error)
PY"
echo
echo "Siap. SGSM: https://$STB_IP:8443  (Insiden & APD untuk rekam sesi)."
echo "Selesai tes: bash deploy/selesai_tes.sh"
