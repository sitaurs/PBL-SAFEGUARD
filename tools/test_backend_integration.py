#!/usr/bin/env python3
"""Run the actual Java API client against the loopback contract fixture and STB bridge."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
ROOT=Path(__file__).resolve().parent.parent

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--android-project',type=Path,default=ROOT/'mobile/android')
    args=parser.parse_args()
    android=args.android_project.resolve()
    if not (android/'gradlew').is_file():parser.error('Android source folder not found')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    origin=f'http://127.0.0.1:{port}'
    with tempfile.TemporaryDirectory(prefix='safeguard-wire-test-') as tmp:
        log=Path(tmp)/'mock.log'
        with log.open('w') as stream:
            mock=subprocess.Popen([sys.executable,str(ROOT/'tools/contract_mock.py'),'--fixture-bridge','--port',str(port)],
                                  cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT)
            try:
                for _ in range(100):
                    if mock.poll() is not None:raise RuntimeError(log.read_text())
                    try:
                        with urllib.request.urlopen(origin+'/health/fixture-ready',timeout=0.5) as response:
                            if json.load(response).get('ready'):break
                    except OSError:pass
                    time.sleep(0.1)
                else:raise RuntimeError('contract fixture did not become ready')
                environment=dict(os.environ,SAFEGUARD_CONTRACT_MOCK_URL=origin)
                if not environment.get('ANDROID_HOME') and not environment.get('ANDROID_SDK_ROOT'):
                    local_sdk=Path.home()/'Android/Sdk'
                    if (local_sdk/'platform-tools/adb').is_file():environment['ANDROID_HOME']=str(local_sdk)
                if not environment.get('JAVA_HOME'):
                    local=Path.home()/'android-studio/jbr'
                    if (local/'bin/java').is_file():environment['JAVA_HOME']=str(local)
                subprocess.run(['bash','gradlew','--offline','--no-daemon','--no-configuration-cache',
                                ':app:assembleDebug',':app:testDebugUnitTest',':app:lintDebug'],
                               cwd=android,env=environment,check=True)
                with urllib.request.urlopen(origin+'/health/fixture-ready',timeout=2) as response:
                    print('PASS loopback cross-component fixture:',json.load(response),flush=True)
            finally:
                mock.terminate()
                try:mock.wait(timeout=10)
                except subprocess.TimeoutExpired:mock.kill();mock.wait()
if __name__=='__main__':main()
