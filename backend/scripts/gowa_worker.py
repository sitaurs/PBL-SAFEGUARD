"""Production gate: process notifications only while the configured real GOWA device is paired."""
import logging
import sys
import time
import threading
import signal
from pathlib import Path
from io import BytesIO
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from safeguard.config import get_settings
from safeguard.db import session_factory
from safeguard.worker import beat, run_once
from safeguard import gowa

class AnnotatedOnly:
    """Do not send historical plain JPEGs after the evidence pipeline migration."""
    def __init__(self, provider):
        self.provider = provider

    def send_image(self, target, caption, jpeg):
        try:
            with Image.open(BytesIO(jpeg)) as im:
                valid = im.getexif().get(270) == 'SafeGuard annotated evidence v1'
        except (OSError, ValueError):
            valid = False
        if not valid:
            return gowa.Result(gowa.FAILED, 'EVIDENCE_NOT_ANNOTATED')
        return self.provider.send_image(target, caption, jpeg)

def ready(s, client=None):
    try:
        r=(client.get if client else httpx.get)(s.gowa_base_url.rstrip('/')+'/devices/'+s.gowa_device_id+'/status',
                    auth=(s.gowa_username,s.gowa_password),timeout=10,follow_redirects=False)
        r.raise_for_status()
        d=r.json().get('results',{})
        return d.get('is_connected') is True and d.get('is_logged_in') is True
    except (httpx.HTTPError,ValueError,TypeError,AttributeError):
        return False


class ConnectionGate:
    """Keep pairing checks off the notification critical path."""
    def __init__(self, settings, client=None):
        self.settings = settings
        self.client = client if client is not None else httpx.Client(follow_redirects=False, timeout=10)
        self.connected = ready(settings, self.client)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._watch, name='wa-status', daemon=True)
        self.thread.start()

    def _watch(self):
        while not self.stop.wait(10 if self.connected else 2):
            self.connected = ready(self.settings, self.client)

def main():
    logging.basicConfig(level=logging.INFO)
    s=get_settings()
    if s.gowa_mode!='real' or not s.gowa_device_id:
        raise SystemExit('Production worker requires real GOWA and configured device.')
    provider=gowa.RealGowa(s)
    gowa.set_adapter(AnnotatedOnly(provider))
    previous=None
    gate=ConnectionGate(s,provider.client)
    next_maintenance=0.0
    shutdown=threading.Event()
    signal.signal(signal.SIGTERM,lambda *_:shutdown.set())
    signal.signal(signal.SIGINT,lambda *_:shutdown.set())
    while not shutdown.is_set():
        try:
            connected=gate.connected
            maintenance=time.monotonic() >= next_maintenance
            if maintenance:next_maintenance=time.monotonic()+5
            if connected!=previous:
                logging.info('GOWA %s','connected; notification worker active' if connected else 'awaiting WhatsApp pairing/connection; jobs held')
                previous=connected
            if connected:
                # A job waiting for evidence must not monopolize every poll
                # while newer confirmed incidents already have their photos.
                run_once(max_jobs=24, concurrency=4, maintenance=maintenance)
            elif maintenance:
                with session_factory()() as db: beat(db)
        except Exception as e:
            logging.warning('Worker cycle unavailable: %s',type(e).__name__)
        shutdown.wait(min(s.worker_poll_s, 0.25) if previous else 1)
    gate.stop.set()

if __name__=='__main__':main()
