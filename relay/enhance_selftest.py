"""OV2640 image quality, sensor isolation, bounded scheduling and uplink tests."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import os
import struct
import time
from types import SimpleNamespace
from unittest.mock import patch

os.environ['RELAY_MODE'] = 'edge'
from PIL import Image
import image_enhance
import relay


def sample():
    im = Image.new('RGB', (640,480), (40,40,40))
    im.paste((250,250,250), (0,0,80,80))
    out=BytesIO(); im.save(out,format='JPEG',quality=90)
    return out.getvalue()


class Sink:
    def __init__(self): self.received=[]; self.skips=[]
    def push(self, data, t_in=None): self.received.append((data,t_in))
    def record(self, data, at): self.skips.append((data,at))


async def main():
    jpeg=sample()
    corrected=image_enhance.enhance_jpeg(jpeg)
    with Image.open(BytesIO(corrected)) as im:
        im.load()
        assert im.size==(640,480)
        assert im.getpixel((320,240))[0] > 65
        assert im.getpixel((20,20))[0] >= 245
    assert image_enhance.LUT==sorted(image_enhance.LUT)
    assert image_enhance.LUT[0]==0 and image_enhance.LUT[255]==255
    with ThreadPoolExecutor(max_workers=1) as executor:
        def link(sensor):
            l=relay.Link('test',app={'enhance_executor':executor})
            l.ws=SimpleNamespace(closed=False);l.id=sensor;l.hello={'sensor':sensor};l.infer=Sink()
            return l
        ov5640=link('OV5640')
        data=struct.pack('<4sIIHH',b'FRM1',5,1234,640,480)+jpeg
        ov5640.frame(data)
        assert ov5640.enhance_task is None and ov5640.infer.received[0][0]==data
        ov2640=link('OV2640')
        before=time.time();ov2640.frame(data)
        await ov2640.enhance_task
        output,at=ov2640.infer.received[0]
        assert output[:16]==data[:16] and output[16:]==ov2640.preview
        assert ov2640.preview_original==jpeg and output!=data and at>=before
        assert ov2640.preview_profile==image_enhance.PROFILE
        assert ov2640.enhance_errors==0
        # Burst input keeps only the freshest pending frame and reports skips.
        slow=link('OV2640');ticks=0
        real=image_enhance.enhance_jpeg
        def work(jpeg): time.sleep(.08);return real(jpeg)
        async def heartbeat():
            nonlocal ticks
            for _ in range(10): ticks+=1;await asyncio.sleep(.005)
        with patch.object(image_enhance,'enhance_jpeg',work):
            for seq in range(40): slow.frame(struct.pack('<4sIIHH',b'FRM1',seq,1234,640,480)+jpeg)
            await asyncio.gather(slow.enhance_task,heartbeat())
        assert ticks==10 and slow.enhance_dropped==39 and len(slow.infer.skips)==39
        assert int.from_bytes(slow.infer.received[-1][0][4:8],'little')==39
        assert len(slow.infer.received)==1
        fallback=link('OV2640')
        with patch.object(image_enhance,'enhance_jpeg',side_effect=RuntimeError('codec failed')):
            fallback.frame(data);await fallback.enhance_task
        assert fallback.infer.received[0][0]==data and fallback.enhance_errors==1
        gone=link('OV2640')
        with patch.object(image_enhance,'enhance_jpeg',work):
            gone.frame(data);await asyncio.sleep(.01)
            gone.ws.closed=True
            await gone.stop_enhancement()
        assert not gone.infer.received
    print('PASS enhancement: shadow lift, highlights, dimensions, FRM1 identity, preview/uplink equality, '
          'OV5640 bypass, bounded latest-frame queue, nonblocking loop, error fallback, disconnect cleanup')


asyncio.run(main())
