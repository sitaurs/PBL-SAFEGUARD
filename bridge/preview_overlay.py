"""Live JPEG overlays. Boxes must belong to this exact frame, never a held engine track."""
from io import BytesIO
import math
from PIL import Image, ImageDraw

MARKER = 'SafeGuard live preview v1'
MAX_AGE_S = 3.0

def latest_result(results, now):
    valid = [r for r in results if r.get('type') == 'result'
             and isinstance(r.get('seq'), int) and isinstance(r.get('t_in'), (int, float))
             and 0 <= now - r['t_in'] <= MAX_AGE_S]
    return max(valid, key=lambda r: r['t_in'], default=None)

def render(jpeg, result=None, *, seq=None, captured_at=None, quality=None, now=None):
    im = Image.open(BytesIO(jpeg))
    if im.format != 'JPEG' or im.width * im.height > 2_000_000:
        raise ValueError('invalid preview image')
    im.load(); im = im.convert('RGB'); draw = ImageDraw.Draw(im)
    count = 0
    if result is not None:
        if (quality != 'exact_frame' or seq != result.get('seq')
                or abs(captured_at - result['t_in']) > .1
                or not 0 <= now - captured_at <= MAX_AGE_S
                or im.size != (result.get('w'), result.get('h'))):
            raise ValueError('preview does not match detection frame')
        for obj in result.get('objects') or []:
            if (len(obj) != 6 or obj[0] not in ('person', 'helmet', 'vest')
                    or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in obj[1:])
                    or not 0 <= obj[1] <= 1):
                continue
            name, conf, x1, y1, x2, y2 = obj
            if not 0 <= x1 < x2 <= im.width or not 0 <= y1 < y2 <= im.height:
                continue
            color = (0, 190, 255) if name == 'person' else (40, 230, 80)
            draw.rectangle((x1,y1,x2,y2), outline=color, width=3)
            label = '%s %.2f' % (name.upper(), conf)
            x,y = min(x1, max(0, im.width-len(label)*7)), max(16, y1)-15
            draw.rectangle(draw.textbbox((x,y),label), fill='black')
            draw.text((x,y),label,fill=color)
            count += 1
        status = 'DETECTION | %d boxes | frame %s' % (count, seq)
    else:
        # Live camera can remain visible during inference outages, with an explicit status.
        status = 'DETECTION UNAVAILABLE'
    draw.rectangle((0,im.height-16,im.width,im.height), fill='black')
    draw.text((3,im.height-14),'SafeGuard | '+status,fill='white')
    exif=Image.Exif(); exif[270]=MARKER
    for quality_setting in (88, 75, 60):
        out=BytesIO(); im.save(out,format='JPEG',quality=quality_setting,exif=exif)
        if out.tell() <= 1048576:
            return out.getvalue()
    raise ValueError('rendered preview exceeds upload limit')
