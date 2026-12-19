#!/usr/bin/env python3
"""Install the local STB integration, with backup and code rollback; never enables backend traffic."""
import argparse
import io
from pathlib import Path
import subprocess
import tarfile
import uuid

ROOT = Path(__file__).resolve().parent.parent
FILES = ('engine/core.py','engine/service.py','engine/backend_journal.py','engine/evidence.py',
         'relay/relay.py','relay/frame_archive.py','relay/alarm_mode.py','bridge/bridge.py','bridge/preview_overlay.py',
         'bridge/safeguard-bridge.service','bridge/bridge.env.example')

REMOTE = r"""
import ast, json, os, shutil, sqlite3, subprocess, sys, time
from pathlib import Path
stage=Path(sys.argv[1])
for p in stage.rglob('*.py'): ast.parse(p.read_text(), filename=str(p))
if Path('/opt/safeguard-bridge/bridge.env').exists():
    raise SystemExit('Existing bridge.env detected: review existing integration before replacing code.')
stamp=time.strftime('%Y%m%d-%H%M%S')
backup=Path('/opt/safeguard-backend-backup-'+stamp);backup.mkdir(mode=0o700)
mapping={
 'engine/core.py':'/opt/engine/core.py',
 'engine/service.py':'/opt/engine/service.py',
 'engine/backend_journal.py':'/opt/engine/backend_journal.py',
 'engine/evidence.py':'/opt/engine/evidence.py',
 'relay/relay.py':'/opt/relay/relay.py',
 'relay/frame_archive.py':'/opt/relay/frame_archive.py',
 'relay/alarm_mode.py':'/opt/relay/alarm_mode.py',
 'bridge/bridge.py':'/opt/safeguard-bridge/bridge.py',
 'bridge/preview_overlay.py':'/opt/safeguard-bridge/preview_overlay.py',
 'bridge/bridge.env.example':'/opt/safeguard-bridge/bridge.env.example',
 'bridge/safeguard-bridge.service':'/etc/systemd/system/safeguard-bridge.service'}
previous={}
for source,target in mapping.items():
    p=Path(target);previous[target]=p.exists()
    if p.exists():
        dest=backup/source;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest)
dbpath=Path('/opt/engine/engine.db')
if dbpath.exists():
    source=sqlite3.connect(str(dbpath));dest=sqlite3.connect(str(backup/'engine.db'))
    source.backup(dest);dest.close();source.close();os.chmod(backup/'engine.db',0o600)
(backup/'files.json').write_text(json.dumps(previous,indent=2))
subprocess.run(['systemctl','stop','safeguard-engine','flint-relay'],check=True)
try:
    for source,target in mapping.items():
        p=Path(target);p.parent.mkdir(parents=True,exist_ok=True)
        temp=p.with_name(p.name+'.integration-new');shutil.copy2(stage/source,temp)
        os.chmod(temp,0o644);os.replace(temp,p)
    subprocess.run(['systemctl','daemon-reload'],check=True)
    subprocess.run(['systemctl','start','flint-relay','safeguard-engine'],check=True)
    time.sleep(4)
    for service in ('flint-relay','safeguard-engine'):
        subprocess.run(['systemctl','is-active','--quiet',service],check=True)
except Exception:
    for source,target in mapping.items():
        p=Path(target)
        if previous[target]:shutil.copy2(backup/source,p)
        elif p.exists():p.unlink()
    subprocess.run(['systemctl','daemon-reload'],check=True)
    subprocess.run(['systemctl','restart','flint-relay','safeguard-engine'],check=True)
    raise
print(json.dumps({'installed':True,'backup':str(backup),'backend_bridge_enabled':False}))
shutil.rmtree(stage)
"""

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host',default='root@armbian.local')
    parser.add_argument('--host-key-alias')
    parser.add_argument('--control-path')
    args=parser.parse_args()
    ssh=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5']
    if args.host_key_alias:ssh += ['-o','HostKeyAlias='+args.host_key_alias]
    if args.control_path:ssh += ['-o','ControlPath='+args.control_path]
    ssh.append(args.host)
    stage='/opt/safeguard-integration-stage-'+uuid.uuid4().hex
    data=io.BytesIO()
    with tarfile.open(fileobj=data,mode='w:gz') as tar:
        for name in FILES:tar.add(ROOT/name,arcname=name)
    subprocess.run(ssh+['mkdir -p '+stage],check=True)
    subprocess.run(ssh+['tar xzf - -C '+stage],input=data.getvalue(),check=True)
    subprocess.run(ssh+["python3 - '"+stage+"'"],input=REMOTE.encode(),check=True)

if __name__=='__main__':main()
