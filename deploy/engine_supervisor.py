#!/usr/bin/env python3
"""Restart the cloud engine after an unexpected exit; stop its child on SIGTERM."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
child = None
stopping = False


def stop(signum, frame):
    global stopping
    stopping = True
    if child is not None and child.poll() is None:
        child.terminate()


def main():
    global child
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopping:
        child = subprocess.Popen([sys.executable, str(ROOT / 'engine/sbx_service.py')], cwd=ROOT/'engine')
        while child.poll() is None:
            if stopping:
                try:
                    child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                break
            time.sleep(.1)
        if not stopping:
            print('cloud engine exited; restarting in 2 seconds', flush=True)
            time.sleep(2)


if __name__ == '__main__':
    main()
