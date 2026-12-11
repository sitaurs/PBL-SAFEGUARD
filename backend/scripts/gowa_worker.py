"""Production gate: process notifications only while the configured real GOWA device is paired."""
import logging
import sys
import time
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

def ready(s):
    try:
        r=httpx.get(s.gowa_base_url.rstrip('/')+'/devices/'+s.gowa_device_id+'/status',
                    auth=(s.gowa_username,s.gowa_password),timeout=10,follow_redirects=False)
        r.raise_for_status()
        d=r.json().get('results',{})
        return d.get('is_connected') is True and d.get('is_logged_in') is True
    except (httpx.HTTPError,ValueError,TypeError,AttributeError):
        return False

def main():
    logging.basicConfig(level=logging.INFO)
    s=get_settings()
    if s.gowa_mode!='real' or not s.gowa_device_id:
        raise SystemExit('Production worker requires real GOWA and configured device.')
    gowa.set_adapter(AnnotatedOnly(gowa.RealGowa(s)))
    previous=None
    next_status_check=0.0
    while True:
        try:
            # Do not put a network status request ahead of every new alert.
            # Sending itself still verifies the provider response.
            if time.monotonic() >= next_status_check:
                connected=ready(s)
                next_status_check=time.monotonic()+(10 if connected else 2)
            else:
                connected=previous
            if connected!=previous:
                logging.info('GOWA %s','connected; notification worker active' if connected else 'awaiting WhatsApp pairing/connection; jobs held')
                previous=connected
            if connected:
                # A job waiting for evidence must not monopolize every poll
                # while newer confirmed incidents already have their photos.
                run_once(max_jobs=25)
            else:
                with session_factory()() as db: beat(db)
        except Exception as e:
            logging.warning('Worker cycle unavailable: %s',type(e).__name__)
        time.sleep(min(s.worker_poll_s, 0.25) if previous else 1)

if __name__=='__main__':main()
