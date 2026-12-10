"""Lightweight OV2640 shadow lift. Executed off the relay event loop."""
from io import BytesIO

try:
    from PIL import Image
except ImportError:
    Image = None

AVAILABLE = Image is not None
PROFILE = 'ov2640-shadow-v1'


def _curve(value):
    # Preserve highlights; smoothly reduce the correction between Y=160..240.
    x = min(1., max(0., (value - 160) / 80))
    weight = 1 - x*x*(3 - 2*x)
    lifted = 255 * (value / 255) ** .65
    return min(255, max(0, round(value + .9 * weight * (lifted - value))))


LUT = [_curve(i) for i in range(256)]


def enhance_jpeg(jpeg):
    if not AVAILABLE:
        raise RuntimeError('Pillow is unavailable')
    with Image.open(BytesIO(jpeg)) as source:
        if source.format != 'JPEG' or source.width * source.height > 2_000_000:
            raise ValueError('unsupported camera JPEG')
        # Change luminance only, retaining chroma and the original dimensions.
        y, cb, cr = source.convert('YCbCr').split()
        corrected = Image.merge('YCbCr', (y.point(LUT), cb, cr))
        out = BytesIO()
        corrected.save(out, format='JPEG', quality=85, subsampling=2, optimize=False)
        result = out.getvalue()
        if len(result) > (1 << 20) - 16:
            raise ValueError('enhanced JPEG exceeds transport limit')
        return result
