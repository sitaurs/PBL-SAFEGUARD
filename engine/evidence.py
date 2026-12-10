"""Render evidence only against the exact inference frame; never infer boxes from another frame."""
from io import BytesIO
import hashlib
import json
import math
from PIL import Image, ImageDraw

MARKER = 'SafeGuard annotated evidence v1'

def prepare(inc, jpeg, seq, captured_at, quality):
    if (quality != 'exact_frame' or seq != inc.get('source_frame_seq')
            or abs(captured_at - inc.get('source_frame_at', -1)) > 0.1):
        raise ValueError('evidence does not match inference frame')
    people = inc.get('evidence_people') or []
    if not people:
        raise ValueError('no currently observed confirmed violator')
    image = Image.open(BytesIO(jpeg))
    if image.format != 'JPEG' or image.size != (inc.get('source_width'), inc.get('source_height')):
        raise ValueError('evidence dimensions do not match inference coordinates')
    image.load(); image = image.convert('RGB')
    draw = ImageDraw.Draw(image)
    width, height = image.size
    for p in people:
        box = p['box']; missing = p['missing']
        if (len(box) != 4 or not all(math.isfinite(v) for v in box)
                or not 0 <= box[0] < box[2] <= width or not 0 <= box[1] < box[3] <= height
                or not missing or any(k not in ('helmet', 'vest') for k in missing)):
            raise ValueError('invalid evidence person')
        draw.rectangle(box, outline=(255, 40, 40), width=3)
        text = 'PERSON %.2f | %s' % (p['conf'], ', '.join('NO '+k.upper() for k in missing))
        x, y = box[0], max(18, box[1]) - 16
        bounds = draw.textbbox((x, y), text)
        draw.rectangle(bounds, fill=(120, 0, 0)); draw.text((x, y), text, fill='white')
    # PPE boxes are observations, not evidence that a particular person wears an item.
    for obj in inc.get('source_objects') or []:
        if len(obj) == 6 and obj[0] in ('helmet', 'vest'):
            b = obj[2:6]
            if all(math.isfinite(v) for v in b) and 0 <= b[0] < b[2] <= width and 0 <= b[1] < b[3] <= height:
                draw.rectangle(b, outline=(40, 230, 80), width=2)
    draw.rectangle((0, height-16, width, height), fill='black')
    draw.text((3, height-14), f"SafeGuard | {inc['cam']} | frame {seq}", fill='white')
    exif = Image.Exif(); exif[270] = MARKER
    output = BytesIO(); image.save(output, format='JPEG', quality=90, exif=exif)
    metadata = {'annotation': MARKER, 'source_sha256': hashlib.sha256(jpeg).hexdigest(),
                'seq': seq, 'captured_at': captured_at, 'people': people,
                'objects': inc.get('source_objects') or []}
    return output.getvalue(), json.dumps(metadata, separators=(',', ':'), allow_nan=False)
