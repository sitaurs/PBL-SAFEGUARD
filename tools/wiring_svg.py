#!/usr/bin/env python3
"""Draw the node wiring diagram (12 V adaptor, step-down 5 V, 12 V fan) as SVG.

  python3 tools/wiring_svg.py      -> results/wiring-node-12v.svg
"""
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / 'results' / 'wiring-node-12v.svg'
W, H = 1320, 800
RED, ORANGE, BLUE, GREEN, PURPLE, GREY = '#d1242f', '#e07b00', '#0b62c4', '#1a7f37', '#8250df', '#57606a'
parts = []


def add(s):
    parts.append(s)


def text(x, y, s, size=14, weight='normal', fill='#1f2328', anchor='start'):
    s = s.replace('&', '&amp;').replace('<', '&lt;')
    add(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}">{s}</text>')


def line(points, color='#1f2328', width=2.2, dash=None):
    d = ' '.join(f'{x},{y}' for x, y in points)
    extra = f' stroke-dasharray="{dash}"' if dash else ''
    add(f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="{width}"{extra} stroke-linejoin="round"/>')


def dot(x, y, color='#1f2328'):
    add(f'<circle cx="{x}" cy="{y}" r="4" fill="{color}"/>')


def box(x, y, w, h, title, sub=(), fill='#f6f8fa', stroke='#57606a'):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
    text(x + w / 2, y + 24, title, 15, 'bold', anchor='middle')
    for i, s in enumerate(sub):
        text(x + w / 2, y + 44 + i * 18, s, 12.5, fill=GREY, anchor='middle')


def ground(x, y):
    """Ground symbol hanging from (x, y)."""
    line([(x, y), (x, y + 10)])
    for i, half in enumerate((11, 7, 3)):
        line([(x - half, y + 10 + i * 5), (x + half, y + 10 + i * 5)], width=2)


def pin(x, y, label, side):
    dot(x, y)
    if side == 'left':
        text(x + 8, y + 5, label, 12.5)
    else:
        text(x - 8, y + 5, label, 12.5, anchor='end')


# ---------------------------------------------------------------- title + legend
text(30, 30, 'Wiring node SafeGuard: adaptor 12 V + step-down 5 V + kipas 12 V', 20, 'bold')
for i, (c, label) in enumerate(((RED, '12 V'), (ORANGE, '5 V'), (BLUE, '3,3 V / sinyal'), (GREEN, 'I2C OLED'))):
    x = 800 + i * 128
    line([(x, 24), (x + 26, 24)], c, 4)
    text(x + 32, 29, label, 13)

# ---------------------------------------------------------------- 12 V side
box(30, 50, 170, 90, 'Adaptor 12 V DC', ('≥ 2 A per node',), fill='#fff5f5', stroke=RED)
pin(200, 75, '+', 'right')
pin(200, 115, '−', 'right')
line([(200, 75), (235, 75)], RED, 3)
add(f'<rect x="235" y="66" width="44" height="18" rx="4" fill="#fff" stroke="{RED}" stroke-width="2"/>')
text(257, 104, 'sekring 1 A', 12, fill=RED, anchor='middle')
line([(279, 75), (1240, 75)], RED, 3)
text(1245, 80, '+12 V', 13, 'bold', RED)
line([(200, 115), (215, 115)])
ground(215, 115)

# step-down
box(300, 140, 240, 120, 'Step-down (buck)', ('LM2596 / MP1584 / XL4015', 'putar trimpot → 5,1 V', 'SEBELUM ESP dipasang'),
    fill='#fff8ee', stroke=ORANGE)
dot(340, 75, RED)
line([(340, 75), (340, 140)], RED, 3)
text(348, 132, 'IN+', 12)
dot(330, 260)
text(338, 254, 'IN−', 12)
ground(330, 260)
dot(420, 260)
text(428, 254, 'OUT−', 12)
ground(420, 260)
dot(510, 260)
text(502, 254, 'OUT+', 12, anchor='end')

# fan (option A: always on)
box(720, 130, 170, 80, 'Kipas 12 V', ('Opsi A: selalu nyala',), fill='#fff5f5', stroke=RED)
dot(760, 75, RED)
line([(760, 75), (760, 130)], RED, 3)
text(768, 124, '+ (merah)', 12)
line([(850, 210), (850, 222)])
ground(850, 222)
text(860, 222, '− (hitam)', 12)

# ---------------------------------------------------------------- 5 V side
line([(510, 260), (510, 285), (560, 285), (560, 420), (600, 420)], ORANGE, 3)
text(566, 305, '+5 V', 13, 'bold', ORANGE)
dot(560, 330, ORANGE)
line([(560, 330), (970, 330), (970, 430), (1000, 430)], ORANGE, 3)
# capacitor near the board
dot(560, 380, ORANGE)
line([(560, 380), (520, 380), (520, 392)], ORANGE, 3)
line([(508, 392), (532, 392)], width=3)
line([(508, 400), (532, 400)], width=3)
ground(520, 400)
text(500, 396, 'C 470 µF', 12, anchor='end')

# ---------------------------------------------------------------- ESP32-S3
box(600, 355, 250, 285, 'ESP32-S3-CAM', ('+ kamera OV5640 (konektor FPC)',), fill='#eef6ff', stroke=BLUE)
pin(600, 420, '5V', 'left')
pin(600, 470, 'GND', 'left')
line([(600, 470), (582, 470)])
ground(582, 470)
right_pins = [(420, 'GPIO14'), (470, 'GPIO41 (SDA)'), (505, 'GPIO42 (SCL)'), (540, '3V3'), (590, 'GPIO21')]
for y, label in right_pins:
    pin(850, y, label, 'right')
dot(725, 640)
text(733, 636, 'GPIO47', 12.5)
line([(725, 640), (725, 670)], PURPLE, 2, '6 4')
text(725, 688, 'opsi B: ke Gate MOSFET kipas', 12, fill=PURPLE, anchor='middle')

# relay module + buzzer
box(1000, 375, 170, 125, 'Modul relay 5 V', ('trigger HIGH',), fill='#fff8ee', stroke=ORANGE)
pin(1000, 430, 'VCC', 'left')
pin(1000, 455, 'GND', 'left')
pin(1000, 480, 'IN', 'left')
line([(1000, 455), (985, 455)])
ground(985, 455)
pin(1170, 430, 'COM', 'right')
pin(1170, 470, 'NO', 'right')
line([(850, 420), (955, 420), (955, 480), (1000, 480)], BLUE, 2.5)
box(1205, 500, 105, 72, 'Buzzer aktif', ('5 V atau 12 V',), fill='#fff', stroke=GREY)
line([(1170, 470), (1240, 470), (1240, 500)], width=2.5)
text(1246, 492, '+', 13, 'bold')
line([(1290, 572), (1290, 584)])
ground(1290, 584)
text(1280, 600, '−', 13, 'bold', anchor='end')
# COM: buzzer supply, 12 V or 5 V
line([(1170, 430), (1185, 430)], width=2.5)
dot(1185, 430)
line([(1210, 75), (1210, 430), (1185, 430)], RED, 2.5, '7 5')
dot(1210, 75, RED)
text(1216, 160, 'buzzer 12 V', 12, 'bold', RED)
line([(970, 330), (1185, 330), (1185, 430)], ORANGE, 2.5, '7 5')
text(1040, 322, 'atau buzzer 5 V', 12, 'bold', ORANGE)
text(1178, 360, 'pilih SATU', 12, 'bold', GREY, 'end')

# OLED
box(1000, 560, 170, 115, 'OLED SSD1306', ('I2C, 4 pin',), fill='#effaf2', stroke=GREEN)
for y, label in ((585, 'SDA'), (608, 'SCK'), (631, 'VDD'), (654, 'GND')):
    pin(1000, y, label, 'left')
line([(850, 470), (935, 470), (935, 585), (1000, 585)], GREEN, 2.5)
line([(850, 505), (920, 505), (920, 608), (1000, 608)], GREEN, 2.5)
line([(850, 540), (905, 540), (905, 631), (1000, 631)], BLUE, 2.5)
line([(1000, 654), (985, 654)])
ground(985, 654)

# button
box(1000, 700, 170, 48, 'Tombol (mute/menu)', (), fill='#f6f8fa')
pin(1000, 724, '', 'left')
line([(850, 590), (890, 590), (890, 724), (1000, 724)], BLUE, 2.5)
line([(1170, 724), (1190, 724)])
ground(1190, 724)
text(1196, 718, 'kaki lain ke GND', 11.5, fill=GREY)

# ---------------------------------------------------------------- option B inset
add(f'<rect x="30" y="455" width="470" height="285" rx="10" fill="#faf7ff" stroke="{PURPLE}" stroke-width="2" stroke-dasharray="8 5"/>')
text(46, 480, 'Opsi B: kipas dinyalakan ESP (lewat MOSFET)', 15, 'bold', PURPLE)
rows = [
    '+12 V  →  kipas +',
    'kipas −  →  Drain MOSFET N (AO3400 / IRLZ44N)',
    'Source  →  GND',
    'GPIO47  →  resistor 220 Ω  →  Gate',
    'Gate  →  resistor 10 kΩ  →  GND (kipas mati saat boot)',
    'dioda 1N5819 / 1N4007 paralel kipas,',
    '      katoda (garis) ke +12 V',
    'Perlu tambahan firmware: kipas nyala kalau',
    'suhu chip tinggi, atau diatur dari SGSM.',
]
for i, r in enumerate(rows):
    text(46, 508 + i * 24, r, 13.5, fill='#1f2328' if i < 7 else GREY)

# ---------------------------------------------------------------- notes
text(30, 772, 'Semua GND (⏚) disambung jadi satu: adaptor −, step-down IN−/OUT−, ESP GND, relay GND, OLED GND, kipas −, tombol, buzzer −.',
     13, 'bold')
text(30, 793, 'Jangan ambil 12 V atau 5 V untuk beban dari pin 3V3. Saat flash lewat USB, cabut adaptor 12 V dulu. Kabel I2C OLED pendek (< 20 cm).', 13)

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H + 10}" width="{W}" height="{H + 10}" '
       f'font-family="Inter, Segoe UI, Roboto, Arial, sans-serif"><rect width="100%" height="100%" fill="#ffffff"/>'
       + ''.join(parts) + '</svg>')
OUT.write_text(svg)
print(OUT, len(svg), 'bytes')
