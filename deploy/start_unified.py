#!/usr/bin/env python3
"""Start/restart co-located YOLO + API; preserve their existing state and credentials."""
import argparse
import os
from pathlib import Path
import signal
import subprocess
import time

ROOT=Path(__file__).resolve().parents[1]

def stop(pidfile):
    if pidfile.exists():
        try:
            pid=int(pidfile.read_text())
            cmd=Path(f'/proc/{pid}/cmdline').read_bytes()
            if str(ROOT).encode() not in cmd and b'uvicorn' not in cmd and b'app.py' not in cmd and b'gowa_worker.py' not in cmd:
                raise RuntimeError('PID no longer belongs to this application')
            os.kill(pid,signal.SIGTERM)
            for _ in range(50):
                if not Path(f'/proc/{pid}').exists():break
                time.sleep(.1)
            if Path(f'/proc/{pid}').exists():
                os.kill(pid,signal.SIGKILL)
        except (ProcessLookupError,FileNotFoundError):pass
        pidfile.unlink(missing_ok=True)

def start(name,args,cwd,env):
    pidfile=ROOT/(name+'.pid');stop(pidfile)
    with open(ROOT/(name+'.log'),'ab') as log:
        p=subprocess.Popen(args,cwd=cwd,env=env,stdout=log,stderr=log,stdin=subprocess.DEVNULL,start_new_session=True)
    pidfile.write_text(str(p.pid));print(name,'started',p.pid)

def runtime_env():
    env=dict(os.environ)
    path=ROOT/'stream.env'
    if path.exists():
        for line in path.read_text().splitlines():
            if line and not line.startswith('#') and '=' in line:
                k,v=line.split('=',1);env[k]=v
    return env

def main():
    p=argparse.ArgumentParser();p.add_argument('--yolo',action='store_true');p.add_argument('--worker',action='store_true')
    p.add_argument('--engine-shadow',action='store_true',help='compare SGSM decisions against SBX frames without buzzer or WA')
    p.add_argument('--engine',action='store_true',help='run the active cloud engine and outbound STB control tunnel')
    a=p.parse_args();env=runtime_env()
    if a.engine and a.engine_shadow:
        p.error('--engine and --engine-shadow are mutually exclusive')
    if a.engine_shadow and not env.get('ENGINE_SHADOW_PIPELINE'):
        p.error('--engine-shadow requires ENGINE_SHADOW_PIPELINE pointing to the current SGSM pipeline.json')
    if a.engine_shadow and not (env.get('ENGINE_SHADOW_TOKEN') or env.get('SBX_ADMIN_TOKEN')):
        p.error('--engine-shadow requires SBX_ADMIN_TOKEN or ENGINE_SHADOW_TOKEN in the private environment')
    if a.yolo:
        env['YOLO_CONFIG_DIR']='/tmp/Ultralytics'
        start('server',[str(ROOT/'.venv/bin/python'),str(ROOT/'server/app.py')],ROOT/'server',env)
    start('backend',[str(ROOT/'.backend-venv/bin/python'),'-m','uvicorn','safeguard.main:app','--host','0.0.0.0','--port','8000','--workers','1'],ROOT/'backend',dict(os.environ))
    if a.worker:
        start('backend-worker',[str(ROOT/'.backend-venv/bin/python'),str(ROOT/'backend/scripts/gowa_worker.py')],ROOT/'backend',dict(os.environ))
    if a.engine or (ROOT/'state/cloud-engine.enabled').exists():
        env.setdefault('ENGINE_DB',str(ROOT/'state/engine.db'))
        env.setdefault('ENGINE_PIPELINE',str(ROOT/'state/pipeline.json'))
        env.setdefault('ENGINE_SESSIONS',str(ROOT/'state/engine-sessions'))
        env.setdefault('ENGINE_SHADOW_URL','http://127.0.0.1:8080')
        env['TZ']='Asia/Jakarta'
        start('engine',[str(ROOT/'.venv/bin/python'),str(ROOT/'deploy/engine_supervisor.py')],ROOT/'engine',env)
    if a.engine_shadow:
        env.setdefault('ENGINE_SHADOW_URL','http://127.0.0.1:8080')
        start('engine-shadow',[str(ROOT/'.venv/bin/python'),str(ROOT/'engine/sbx_shadow.py')],ROOT/'engine',env)
if __name__=='__main__':main()
