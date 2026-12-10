#!/usr/bin/env python3
"""Wiring node SafeGuard pakai foto komponen nyata (results/assets/*.jpeg|png).
  python3 tools/wiring_foto.py   -> results/wiring-node-foto.svg + results/wiring-node-foto.png

Koordinat pin diukur dari foto aslinya (piksel foto), lalu dipetakan ke kanvas.
"""
import base64
import io
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'results' / 'assets'
OUT_SVG = ROOT / 'results' / 'wiring-node-foto.svg'
OUT_PNG = ROOT / 'results' / 'wiring-node-foto.png'
W, H = 1920, 1080

C12 = '#dc2626'    # +12 V
C5 = '#f97316'     # +5 V
C33 = '#c026d3'    # +3,3 V
CGND = '#111827'   # GND
CRELAY = '#ca8a04' # GPIO14 -> relay S
CSDA = '#16a34a'   # GPIO41 SDA
CSCL = '#2563eb'   # GPIO42 SCL
CBTN = '#0891b2'   # GPIO21 tombol
CBUZ = '#9f1239'   # relay NO -> buzzer +
INK, GREY = '#111827', '#4b5563'

parts = []


def add(s):
    parts.append(s)


def esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def text(x, y, s, size=16, weight='normal', fill=INK, anchor='start', halo=False, rotate=None):
    extra = ' paint-order="stroke" stroke="#fff" stroke-width="4" stroke-linejoin="round"' if halo else ''
    rot = f' transform="rotate({rotate} {x} {y})"' if rotate is not None else ''
    add(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" fill="{fill}" '
        f'text-anchor="{anchor}"{extra}{rot}>{esc(s)}</text>')


class Part:
    """A photo, cropped to its content, scaled and placed with its crop corner at (x, y)."""

    def __init__(self, file, crop, scale, x, y, pins, mime='jpeg'):
        self.file, self.crop, self.s, self.x, self.y, self.pins, self.mime = file, crop, scale, x, y, pins, mime
        self.w = (crop[2] - crop[0]) * scale
        self.h = (crop[3] - crop[1]) * scale

    def p(self, name):
        px, py = self.pins[name]
        return (self.x + (px - self.crop[0]) * self.s, self.y + (py - self.crop[1]) * self.s)

    def draw(self):
        im = Image.open(ASSETS / self.file).convert('RGB').crop(self.crop)
        im = im.point(lambda v: 255 if v >= 236 else v)  # off-white photo background -> white
        # 2x pixels for the 2x PNG render, never upscale past the source
        tw = min(int(self.w * 2), im.width * 3)
        th = int(tw * im.height / im.width)
        im = im.resize((tw, th), Image.LANCZOS)
        buf = io.BytesIO()
        if self.mime == 'png':
            im.save(buf, 'PNG', optimize=True)
        else:
            im.save(buf, 'JPEG', quality=90)
        b64 = base64.b64encode(buf.getvalue()).decode()
        add(f'<image x="{self.x:.1f}" y="{self.y:.1f}" width="{self.w:.1f}" height="{self.h:.1f}" '
            f'href="data:image/{self.mime};base64,{b64}"/>')


def rounded(points, r=10):
    """Orthogonal polyline -> SVG path with rounded corners."""
    if len(points) < 3:
        return 'M ' + ' L '.join(f'{x:.1f} {y:.1f}' for x, y in points)
    d = [f'M {points[0][0]:.1f} {points[0][1]:.1f}']
    for i in range(1, len(points) - 1):
        (x0, y0), (x1, y1), (x2, y2) = points[i - 1], points[i], points[i + 1]
        l1 = max(abs(x1 - x0), abs(y1 - y0))
        l2 = max(abs(x2 - x1), abs(y2 - y1))
        rr = min(r, l1 / 2, l2 / 2)
        ax = x1 - rr * ((x1 > x0) - (x1 < x0)) if l1 else x1
        ay = y1 - rr * ((y1 > y0) - (y1 < y0)) if l1 else y1
        bx = x1 + rr * ((x2 > x1) - (x2 < x1)) if l2 else x1
        by = y1 + rr * ((y2 > y1) - (y2 < y1)) if l2 else y1
        d.append(f'L {ax:.1f} {ay:.1f} Q {x1:.1f} {y1:.1f} {bx:.1f} {by:.1f}')
    d.append(f'L {points[-1][0]:.1f} {points[-1][1]:.1f}')
    return ' '.join(d)


wires = []  # drawn after the photos


def wire(points, color, width=5, ends=True):
    wires.append((points, color, width, ends))


def draw_wires():
    for pts, color, width, ends in wires:  # white halo first: crossings stay readable
        add(f'<path d="{rounded(pts)}" fill="none" stroke="#fff" stroke-width="{width + 5}" '
            f'stroke-linecap="round" stroke-linejoin="round"/>')
        add(f'<path d="{rounded(pts)}" fill="none" stroke="{color}" stroke-width="{width}" '
            f'stroke-linecap="round" stroke-linejoin="round"/>')
    for pts, color, width, ends in wires:
        if ends:
            for x, y in (pts[0], pts[-1]):
                add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6.5" fill="{color}" stroke="#fff" stroke-width="2.5"/>')


def junction(x, y, color):
    add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7.5" fill="{color}" stroke="#fff" stroke-width="2.5"/>')


def tag(x, y, s, color, anchor='middle', size=15, rotate=None):
    """Small coloured label pill."""
    w = 9 * len(s) * size / 15 + 14
    hgt = size + 9
    if rotate is not None:
        add(f'<g transform="rotate({rotate} {x:.1f} {y:.1f})">')
    x0 = x - w / 2 if anchor == 'middle' else (x if anchor == 'start' else x - w)
    add(f'<rect x="{x0:.1f}" y="{y - hgt / 2:.1f}" width="{w:.1f}" height="{hgt}" rx="{hgt / 2}" '
        f'fill="{color}" stroke="#fff" stroke-width="2"/>')
    add(f'<text x="{x0 + w / 2:.1f}" y="{y + size * 0.36:.1f}" font-size="{size}" font-weight="bold" '
        f'fill="#fff" text-anchor="middle">{esc(s)}</text>')
    if rotate is not None:
        add('</g>')


def caption(x, y, title, sub=(), anchor='middle'):
    text(x, y, title, 18, 'bold', anchor=anchor, halo=True)
    for i, s in enumerate(sub):
        text(x, y + 22 + i * 20, s, 15, fill=GREY, anchor=anchor, halo=True)


# ------------------------------------------------------------------ parts (pins in photo pixels)
esp = Part('esp32 s3 cam.png', (0, 0, 475, 227), 1.6, 680, 430, {
    '5V': (90.0, 24.7), 'G14': (106.8, 24.7), '3V3': (409.4, 24.7),
    'GND': (90.0, 192.5), 'G21': (140.4, 192.5), 'G41': (325.3, 192.5), 'G42': (342.2, 192.5)}, mime='png')
dc = Part('dc jack female.jpeg', (32, 0, 521, 554), 0.34, 40, 150, {'-': (390, 50), '+': (457, 83)})
fan = Part('fan dc 12.jpeg', (13, 83, 429, 390), 0.45, 40, 395, {'blk': (117, 362), 'red': (117, 380)})
sd = Part('step down.jpeg', (59, 144, 382, 301), 1.0, 150, 625, {
    'IN+': (71, 158), 'IN-': (72, 288), 'OUT+': (366, 155), 'OUT-': (369, 288)})
buz = Part('buzzer.jpeg', (25, 96, 426, 386), 0.5, 1150, 130, {'red': (414, 291), 'blk': (296, 357)})
rel = Part('relay 1 channel.jpeg', (56, 178, 504, 379), 0.62, 1440, 150, {
    'NO': (112, 210), 'COM': (112, 258), 'NC': (112, 312), 'S': (453, 240), 'GND': (453, 267), 'VCC': (453, 295)})
oled = Part('oled 0.96.jpeg', (36, 31, 418, 417), 0.55, 1490, 480, {
    'GND': (173, 50), 'VCC': (208, 50), 'SCL': (242, 50), 'SDA': (277, 50)})
btn = Part('tactile button.jpeg', (17, 23, 217, 201), 0.62, 860, 870, {'a': (66, 196), 'b': (200, 145)})
PARTS = [esp, dc, fan, sd, buz, rel, oled, btn]

# ------------------------------------------------------------------ wires
P = lambda part, pin: part.p(pin)  # noqa: E731
dcp, dcm = P(dc, '+'), P(dc, '-')
inp, inm, outp, outm = P(sd, 'IN+'), P(sd, 'IN-'), P(sd, 'OUT+'), P(sd, 'OUT-')
e5, e14, e33 = P(esp, '5V'), P(esp, 'G14'), P(esp, '3V3')
eg, e21, e41, e42 = P(esp, 'GND'), P(esp, 'G21'), P(esp, 'G41'), P(esp, 'G42')
fr, fb = P(fan, 'red'), P(fan, 'blk')
br, bb = P(buz, 'red'), P(buz, 'blk')
rno, rcom, rs, rg, rv = P(rel, 'NO'), P(rel, 'COM'), P(rel, 'S'), P(rel, 'GND'), P(rel, 'VCC')
og, ov, oscl, osda = P(oled, 'GND'), P(oled, 'VCC'), P(oled, 'SCL'), P(oled, 'SDA')
ba, bbt = P(btn, 'a'), P(btn, 'b')

X12 = 262            # vertical 12 V line next to the DC jack
Y12 = 352            # 12 V line to the relay COM
GX, GY = 28, 1032    # GND trunk (left) and GND bus (bottom)
GTOP = 112           # GND line along the top (buzzer -)

# +12 V
wire([dcp, (X12, dcp[1])], C12, ends=False)
wire([(X12, dcp[1]), (X12, 598), (inp[0], 598), inp], C12)
wire([fr, (72, fr[1]), (72, 548), (X12, 548)], C12)
wire([(X12, Y12), (1400, Y12), (1400, rcom[1]), rcom], C12)
# buzzer + from relay NO (12 V only while the relay is on)
wire([br, (1380, br[1]), (1380, rno[1]), rno], CBUZ)
# GND
wire([(GX, GTOP), (GX, GY), (1880, GY)], CGND, width=7, ends=False)
wire([dcm, (dcm[0], GTOP)], CGND)
wire([bb, (bb[0], 296), (1112, 296), (1112, GTOP), (GX, GTOP)], CGND)
wire([fb, (GX, fb[1])], CGND)
wire([inm, (GX, inm[1])], CGND)
wire([outm, (500, outm[1]), (500, 858), (eg[0], 858), eg], CGND)
wire([(eg[0], 858), (eg[0], GY)], CGND, ends=False)
wire([bbt, (1012, bbt[1]), (1012, GY)], CGND)
wire([rg, (1862, rg[1]), (1862, GY)], CGND)
wire([og, (og[0], 452), (1462, 452), (1462, GY)], CGND)
# +5 V
wire([outp, (520, outp[1]), (520, 404), (e5[0], 404), e5], C5)
# +3,3 V
wire([e33, (e33[0], 418), (1790, 418), (1790, rv[1]), rv], C33)
wire([(ov[0], 418), ov], C33)
# GPIO14 -> relay S
wire([e14, (e14[0], 384), (1832, 384), (1832, rs[1]), rs], CRELAY)
# I2C
wire([e41, (e41[0], 838), (1748, 838), (1748, 432), (osda[0], 432), osda], CSDA)
wire([e42, (e42[0], 816), (1726, 816), (1726, 466), (oscl[0], 466), oscl], CSCL)
# button
wire([e21, (e21[0], 848), (842, 848), (842, ba[1]), ba], CBTN)

JUNCTIONS = [((X12, dcp[1]), C12), ((X12, 548), C12), ((X12, Y12), C12), ((dcm[0], GTOP), CGND), ((GX, GTOP), CGND),
             ((GX, fb[1]), CGND), ((GX, inm[1]), CGND), ((eg[0], 858), CGND), ((1012, GY), CGND),
             ((1862, GY), CGND), ((1462, GY), CGND), ((eg[0], GY), CGND), ((ov[0], 418), C33)]


def build():
    add(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
        f'font-family="Inter, Noto Sans, Liberation Sans, Arial, sans-serif">')
    add(f'<rect width="{W}" height="{H}" fill="#ffffff"/>')
    text(40, 52, 'Wiring Node SafeGuard APD', 34, 'bold')
    text(40, 84, 'ESP32-S3 CAM + OLED 0,96" + tombol + relay & buzzer  •  adaptor 12 V → step-down 5 V  •  kipas 12 V',
         18, fill=GREY)
    for part in PARTS:
        part.draw()
    draw_wires()
    for (x, y), c in JUNCTIONS:
        junction(x, y, c)

    # pin tags on the ESP header (vertical so neighbours do not overlap)
    tag(e5[0], e5[1] - 40, '5V', C5, rotate=-90, size=13)
    tag(e14[0], e14[1] - 46, 'G14', CRELAY, rotate=-90, size=13)
    tag(e33[0], e33[1] - 32, '3V3', C33, rotate=-90, size=13)
    tag(eg[0], eg[1] + 46, 'GND', CGND, rotate=-90, size=13)
    tag(e21[0], e21[1] + 46, 'G21', CBTN, rotate=-90, size=13)
    tag(e41[0], e41[1] + 46, 'G41', CSDA, rotate=-90, size=13)
    tag(e42[0], e42[1] + 40, 'G42', CSCL, rotate=-90, size=13)

    # terminal labels (outside the photos where possible)
    text(dcm[0] - 10, dcm[1] - 8, '−', 24, 'bold', anchor='end', halo=True)
    text(dcp[0] + 26, dcp[1] - 8, '+', 24, 'bold', fill=C12, halo=True)
    text(inp[0] - 12, inp[1] + 5, 'IN+', 14, 'bold', anchor='end', halo=True)
    text(inm[0] - 12, inm[1] + 22, 'IN−', 14, 'bold', anchor='end', halo=True)
    text(outp[0] + 14, outp[1] - 10, 'OUT+', 14, 'bold', halo=True)
    text(outm[0] + 14, outm[1] + 22, 'OUT−', 14, 'bold', halo=True)
    text(rno[0] + 12, rno[1] + 5, 'NO', 13, 'bold', halo=True)
    text(rcom[0] + 12, rcom[1] + 5, 'COM', 13, 'bold', halo=True)
    for (x, y), s in ((rs, 'S'), (rg, '−'), (rv, '+')):
        text(x - 12, y + 5, s, 14, 'bold', anchor='end', halo=True)

    # captions
    caption(dc.x + dc.w / 2 + 10, dc.y + dc.h + 22, 'DC jack female', ['dari adaptor 12 V'])
    text(fan.x + 4, 580, 'Kipas DC 12 V', 18, 'bold', halo=True)
    text(fan.x + 4 + 128, 580, '(selalu nyala)', 15, fill=GREY, halo=True)
    caption(sd.x + sd.w / 2, sd.y + sd.h + 26, 'Step-down LM2596', ['putar trimpot ke 5,1 V dulu'])
    caption(esp.x + esp.w / 2, esp.y - 14, 'ESP32-S3 CAM + kamera OV5640')
    caption(1096, 190, 'Buzzer aktif', ['bunyi saat relay ON'], anchor='end')
    caption(rel.x + rel.w / 2, rel.y - 14, 'Relay 1 channel 5 V')
    caption(oled.x + oled.w / 2, oled.y + oled.h + 22, 'OLED 0,96" I2C', ['status & menu'])
    caption(btn.x + btn.w + 40, btn.y + 36, 'Tombol', ['klik: ganti halaman / bisukan alarm',
                                                      'tahan 2 dtk: buka menu / OK'], anchor='start')
    text(60, GY - 12, 'GND bersama: semua GND disambung jadi satu', 15, 'bold', fill=INK, halo=True)

    # notes
    nx, ny = 1488, 892
    add(f'<rect x="{nx - 14}" y="{ny - 26}" width="360" height="128" rx="10" fill="#fff7ed" stroke="#fdba74" stroke-width="1.5"/>')
    text(nx, ny, 'Catatan', 15, 'bold')
    for i, line in enumerate(['• Setel step-down 5,1 V sebelum ESP dipasang.',
                              '• Cabut adaptor 12 V saat flash lewat USB.',
                              '• Relay kumparan 5 V; kalau di 3,3 V klik tidak',
                              '\u00a0\u00a0\u00a0stabil, pindah + relay ke pin 5V.']):
        text(nx, ny + 22 + i * 21, line, 13.5, fill=INK)

    # legend
    lx, ly = 40, 1066
    items = [(C12, '12 V'), (C5, '5 V'), (C33, '3,3 V'), (CGND, 'GND'), (CRELAY, 'G14 → relay S'),
             (CSDA, 'G41 → SDA'), (CSCL, 'G42 → SCL'), (CBTN, 'G21 → tombol'), (CBUZ, 'relay NO → buzzer +')]
    for c, s in items:
        add(f'<line x1="{lx}" y1="{ly - 5}" x2="{lx + 26}" y2="{ly - 5}" stroke="{c}" stroke-width="6" stroke-linecap="round"/>')
        text(lx + 34, ly, s, 14)
        lx += 34 + 8.2 * len(s) + 30
    add('</svg>')
    return '\n'.join(parts)


def main():
    svg = build()
    OUT_SVG.write_text(svg, encoding='utf-8')
    with tempfile.TemporaryDirectory() as tmp:
        html = Path(tmp) / 'w.html'
        html.write_text(f'<html><body style="margin:0">{svg}</body></html>', encoding='utf-8')
        subprocess.run(['google-chrome', '--headless=new', '--disable-gpu', '--hide-scrollbars',
                        f'--window-size={W},{H}', '--force-device-scale-factor=2',
                        f'--screenshot={OUT_PNG}', html.as_uri()],
                       check=True, capture_output=True, timeout=60)
    print(OUT_SVG, OUT_SVG.stat().st_size // 1024, 'KB')
    print(OUT_PNG, OUT_PNG.stat().st_size // 1024, 'KB')


if __name__ == '__main__':
    main()
