#!/usr/bin/env python3
"""PPT PBL SafeGuard APD (susunan dari docs/handoff/RENCANA_PPT_PBL.md draf 3).
  python3 tools/build_ppt_pbl.py  -> results/PPT_PBL_SafeGuard_APD_v1.pptx (tidak menimpa file lain)
"""
from pathlib import Path

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / 'results' / 'assets' / 'SafeGuard_APD_Visual_Assets'
R = ROOT / 'results'
OUT = R / 'PPT_PBL_SafeGuard_APD_v3.pptx'

NAVY, STEEL, YEL, ORG = '101820', '263746', 'FFC928', 'F97316'
WHITE, MUTED = 'FFFFFF', 'B6C2CF'
GREEN, BLUE, PURPLE = '22C55E', '3B82F6', 'A855F7'
RED = 'EF4444'
FONT = 'Calibri'

prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
BLANK = prs.slide_layouts[6]


def rgb(h):
    return RGBColor.from_string(h)


def rect(s, x, y, w, h, fill, line=None, shape=MSO_SHAPE.RECTANGLE, radius=None):
    sh = s.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    sh.fill.solid()
    sh.fill.fore_color.rgb = rgb(fill)
    if line:
        sh.line.color.rgb = rgb(line)
        sh.line.width = Pt(1.5)
    else:
        sh.line.fill.background()
    sh.shadow.inherit = False
    if radius is not None and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        sh.adjustments[0] = radius
    return sh


def text(s, x, y, w, h, lines, size=18, color=WHITE, bold=False, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP,
         bullet=False, spacing=4):
    tb = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.05)
    tf.margin_top = tf.margin_bottom = Inches(0.03)
    if isinstance(lines, str):
        lines = [lines]
    for i, ln in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(spacing)
        runs = ln if isinstance(ln, list) else [(ln, {})]
        if bullet:
            r = p.add_run()
            r.text = '•  '
            r.font.size, r.font.name, r.font.color.rgb, r.font.bold = Pt(size), FONT, rgb(YEL), True
        for t, st in runs:
            r = p.add_run()
            r.text = t
            r.font.size = Pt(st.get('size', size))
            r.font.name = FONT
            r.font.bold = st.get('bold', bold)
            r.font.color.rgb = rgb(st.get('color', color))
    return tb


def img(s, path, x, y, w=None, h=None):
    """Place an image inside the box (x, y, w, h), keeping its aspect ratio, centred."""
    im = Image.open(path)
    ar = im.width / im.height
    if w and h:
        if w / h > ar:
            nw, nh = h * ar, h
        else:
            nw, nh = w, w / ar
        x, y = x + (w - nw) / 2, y + (h - nh) / 2
    elif w:
        nw, nh = w, w / ar
    else:
        nw, nh = h * ar, h
    return s.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(nw), Inches(nh))


def arrow(s, x1, y1, x2, y2, color=MUTED, width=3):
    c = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    c.line.color.rgb = rgb(color)
    c.line.width = Pt(width)
    ln = c.line._get_or_add_ln()
    t = etree.SubElement(ln, qn('a:tailEnd'))
    t.set('type', 'triangle')
    t.set('w', 'med')
    t.set('len', 'med')
    return c


def slide(title, kicker='', color=YEL, num=True):
    s = prs.slides.add_slide(BLANK)
    bg = s.background.fill
    bg.solid()
    bg.fore_color.rgb = rgb(NAVY)
    rect(s, 0, 0, 0.16, 7.5, color)
    if kicker:
        text(s, 0.55, 0.32, 9, 0.4, kicker.upper(), 13, color, True)
    text(s, 0.55, 0.62, 12.3, 0.9, title, 30, WHITE, True)
    if num:
        text(s, 12.2, 7.0, 0.9, 0.35, str(len(prs.slides)), 12, MUTED, align=PP_ALIGN.RIGHT)
        text(s, 0.55, 7.0, 6, 0.35, 'SafeGuard APD  •  PBL Semester 5', 12, MUTED)
    return s


def card(s, x, y, w, h, title, body, color, icon=None, size=15, title_size=19):
    rect(s, x, y, w, h, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
    rect(s, x, y, w, 0.08, color)
    ty = y + 0.2
    if icon:
        img(s, icon, x + 0.2, ty, 1.0, 1.0)
        text(s, x + 1.3, ty, w - 1.45, 1.0, title, title_size, WHITE, True, anchor=MSO_ANCHOR.MIDDLE)
        ty += 1.1
    else:
        text(s, x + 0.2, ty, w - 0.4, 0.5, title, title_size, WHITE, True)
        ty += 0.55
    text(s, x + 0.2, ty, w - 0.4, h - (ty - y) - 0.1, body, size, MUTED, bullet=isinstance(body, list) and len(body) > 1)


# ===================================================================== 1. cover
s = slide('', num=False)
img(s, A / '15_Decorations' / 'hazard.png', 0.55, 0.45, h=0.35)
text(s, 0.55, 1.2, 7.4, 0.5, 'PBL SEMESTER 5  •  IoT  •  AI  •  MOBILE', 16, YEL, True)
text(s, 0.55, 1.75, 7.4, 1.3, 'SafeGuard APD', 60, WHITE, True)
text(s, 0.55, 3.05, 7.2, 1.3, 'Sistem pemantau helm dan rompi otomatis dengan kamera IoT, AI, dan aplikasi Android',
     24, MUTED)
rect(s, 0.55, 4.55, 6.8, 0.04, YEL)
text(s, 0.55, 4.75, 7.2, 1.6, ['Kelompok: ……………………', 'Anggota: ……………………', 'Dosen pembimbing: ……………………'],
     18, WHITE)
text(s, 0.55, 6.55, 7, 0.4, 'Politeknik Negeri Malang  •  2026', 15, MUTED)
img(s, A / '05_Node_Concept' / 'enclosed_node.png', 7.7, 1.0, 5.3, 4.6)
img(s, A / '01_Workers' / 'complete.png', 11.6, 3.9, h=3.3)

# ===================================================================== 2. apa yang kita buat
s = slide('Pengawasan APD secara manual tidak bisa terus-menerus', 'Apa yang kita buat')
card(s, 0.55, 1.65, 5.95, 5.1, 'Masalah', ['Pengawas tidak bisa melihat semua area setiap saat',
                                           'Pekerja tanpa helm atau rompi sering lolos',
                                           'Tidak ada catatan kapan dan di mana pelanggaran terjadi'], RED, size=18)
img(s, A / '03_Problem_Solution' / 'manual.png', 1.2, 4.4, 4.6, 2.2)
card(s, 6.85, 1.65, 5.95, 5.1, 'Yang kita buat', ['Kamera memantau area kerja terus-menerus',
                                                  'AI mengenali orang, helm, dan rompi',
                                                  'Buzzer menegur langsung di lokasi',
                                                  'Insiden tercatat, PIC diberi tahu lewat aplikasi'], GREEN, size=18)
img(s, A / '03_Problem_Solution' / 'monitoring.png', 7.5, 4.6, 4.6, 2.0)

# ===================================================================== 3. safeguard itu apa
s = slide('SafeGuard memantau helm dan rompi secara otomatis', 'SafeGuard APD itu apa')
feat = [('Deteksi otomatis', 'Kamera + YOLO mengenali orang, helm, dan rompi', A / '09_AI' / 'chip.png', PURPLE),
        ('Teguran di lokasi', 'Buzzer berbunyi lewat relay di node kamera', A / '12_Alarm' / 'siren.png', GREEN),
        ('Insiden tercatat', 'Waktu, kamera, dan foto bukti disimpan di STB', A / '12_Alarm' / 'incident.png', BLUE),
        ('PIC diberi tahu', 'Insiden dan status kamera tampil di aplikasi', A / '07_Communication' / 'two_way.png', ORG)]
for i, (t, b, ic, c) in enumerate(feat):
    card(s, 0.55 + i * 3.12, 1.65, 2.95, 2.75, t, b, c, icon=ic, size=15, title_size=18)
text(s, 0.55, 4.65, 12, 0.4, 'Yang dinilai untuk setiap orang di kamera:', 17, YEL, True)
workers = [('complete.png', 'Helm + rompi', 'AMAN', GREEN), ('helmet_only.png', 'Tanpa rompi', 'MELANGGAR', RED),
           ('vest_only.png', 'Tanpa helm', 'MELANGGAR', RED), ('neither.png', 'Tanpa keduanya', 'MELANGGAR', RED),
           ('occluded.png', 'Tertutup / terlalu jauh', 'TIDAK BISA DINILAI', MUTED)]
for i, (f, t, v, c) in enumerate(workers):
    x = 0.55 + i * 2.5
    img(s, A / '01_Workers' / f, x, 5.1, 0.8, 1.75)
    text(s, x + 0.85, 5.3, 1.6, 0.7, t, 14, WHITE, True, spacing=0)
    text(s, x + 0.85, 6.05, 1.6, 0.6, v, 13, c, True)

# ===================================================================== 3b. manfaat + dasar
s = slide('Untuk apa dan di mana: area yang wajib helm dan rompi', 'Manfaat dan dasarnya')
card(s, 0.55, 1.65, 4.0, 3.0, 'Dipakai di mana', ['Proyek konstruksi', 'Bengkel dan lab praktik',
                                                  'Gudang dan pabrik'], ORG, size=17)
card(s, 4.7, 1.65, 4.0, 3.0, 'Untuk apa', ['Menegur saat itu juga (buzzer)', 'Bukti: waktu, kamera, foto',
                                           'Data evaluasi K3 untuk PIC'], GREEN, size=17)
card(s, 8.85, 1.65, 3.95, 3.0, 'Wajib menurut aturan', ['UU 1/1970 Pasal 12b & 14c [1]',
                                                         'Permenakertrans PER.08/MEN/VII/2010 tentang APD [2]'],
     BLUE, size=17)
for i, (big, lab, c) in enumerate([('319.224', 'kasus kecelakaan kerja dilaporkan di Indonesia, 2024 [3]', RED),
                                   ('2,93 juta', 'pekerja meninggal per tahun karena faktor kerja (ILO) [4]', RED),
                                   ('0,42×', 'peluang cedera dalam kepala saat jatuh bila memakai helm [5]', GREEN)]):
    x = 0.55 + i * 4.15
    rect(s, x, 4.9, 3.95, 1.85, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    text(s, x + 0.2, 4.98, 3.6, 0.8, big, 36, c, True)
    text(s, x + 0.2, 5.8, 3.6, 0.9, lab, 14, MUTED)

# ===================================================================== 4. blok diagram


def block(s, x, y, w, h, title, items, color, icon):
    rect(s, x, y, w, h, STEEL, line=color, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
    rect(s, x, y, w, 0.5, color, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.3)
    text(s, x + 0.1, y + 0.04, w - 0.2, 0.45, title, 17, NAVY, True, align=PP_ALIGN.CENTER)
    if items:
        img(s, icon, x + 0.2, y + 0.65, w - 0.4, 1.05)
        text(s, x + 0.2, y + 1.8, w - 0.4, h - 1.9, items, 14, WHITE, bullet=True, spacing=2)
    else:
        img(s, icon, x + 0.2, y + 0.6, 1.2, h - 0.7)


def diagram(s, top=1.6, step=None):
    block(s, 0.55, top, 2.5, 3.6, 'Node kamera ×3', ['ESP32-S3 + OV5640', 'OLED + tombol', 'Relay + buzzer'],
          GREEN, A / '04_Electronics' / 'esp32_concept.png')
    block(s, 3.8, top, 1.9, 3.6, 'Router Wi-Fi', ['Tenda N300', 'Wi-Fi 2,4 GHz', 'jaringan lokal'],
          GREEN, A / '06_Infrastructure' / 'router.png')
    block(s, 6.45, top, 2.6, 3.6, 'STB (gateway)', ['Gateway node', 'Decision engine', 'SGSM (web)',
                                                     'Database insiden'], BLUE, A / '06_Infrastructure' / 'stb.png')
    block(s, 9.8, top - 0.05, 2.95, 1.75, 'Cloud Sandbox', [], PURPLE, A / '06_Infrastructure' / 'cloud.png')
    text(s, 11.05, top + 0.6, 1.65, 1.0, ['YOLO11s', 'OpenVINO'], 14, WHITE, anchor=MSO_ANCHOR.MIDDLE, spacing=0)
    block(s, 9.8, top + 1.95, 2.95, 1.65, 'Aplikasi (PIC)', [], ORG, A / '06_Infrastructure' / 'phone.png')
    text(s, 11.05, top + 2.5, 1.65, 1.05, ['insiden', 'status kamera', 'mute'], 14, WHITE, anchor=MSO_ANCHOR.MIDDLE,
         spacing=0)
    for x1, x2 in ((3.08, 3.77), (5.73, 6.42)):
        arrow(s, x1, top + 1.1, x2, top + 1.1, GREEN)
        arrow(s, x2, top + 2.6, x1, top + 2.6, BLUE)
    arrow(s, 9.08, top + 0.6, 9.77, top + 0.6, BLUE)
    arrow(s, 9.77, top + 1.25, 9.08, top + 1.25, PURPLE)
    arrow(s, 9.08, top + 2.85, 9.77, top + 2.85, BLUE)
    lab = [(3.0, top + 0.45, 'foto\nWi-Fi'), (3.0, top + 2.65, 'perintah\nbuzzer'),
           (5.65, top + 0.45, 'foto\nLAN'), (5.65, top + 2.65, 'perintah\nbuzzer'),
           (9.0, top + 0.05, 'foto'), (9.0, top + 1.3, 'deteksi'), (9.0, top + 2.9, 'insiden')]
    for x, y, t in lab:
        text(s, x, y, 0.85, 0.6, t.split('\n'), 11, MUTED, align=PP_ALIGN.CENTER, spacing=0)


s = slide('Node kamera, router, STB, cloud, dan aplikasi', 'Blok diagram')
diagram(s, 1.75)
text(s, 0.55, 5.75, 12.2, 1.0, ['Node dan STB tersambung ke router Wi-Fi yang sama. STB meneruskan gambar ke cloud, '
                                'menerima hasil YOLO, memutuskan alarm, lalu mengirim perintah buzzer balik lewat router.'],
     17, MUTED)

# ===================================================================== 5. alur kerja
s = slide('Dari foto sampai buzzer berbunyi dalam beberapa detik', 'Alur kerja')
steps = [('Node memotret', '±15 foto per detik (VGA 640×480)', GREEN),
         ('Lewat router', 'Wi-Fi 2,4 GHz ke router Tenda, lalu ke STB', GREEN),
         ('STB ke cloud', 'Foto diteruskan ke Docker Sandbox', BLUE),
         ('YOLO mendeteksi', 'Mencari orang, helm, dan rompi', PURPLE),
         ('Hasil kembali', '±0,4 detik sejak foto tiba di STB', PURPLE),
         ('STB menilai', 'Setiap orang dipastikan selama beberapa detik', BLUE),
         ('Aksi', 'Buzzer bunyi, insiden tercatat, aplikasi diberi tahu', ORG)]
for i, (t, b, c) in enumerate(steps):
    row, col = divmod(i, 4)
    x = 0.55 + col * 3.12
    y = 1.75 + row * 2.55
    rect(s, x, y, 2.9, 2.2, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
    circ = rect(s, x + 0.2, y + 0.2, 0.7, 0.7, c, shape=MSO_SHAPE.OVAL)
    tf = circ.text_frame
    tf.text = str(i + 1)
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    p.runs[0].font.size, p.runs[0].font.bold, p.runs[0].font.name = Pt(22), True, FONT
    p.runs[0].font.color.rgb = rgb(NAVY)
    text(s, x + 1.0, y + 0.22, 1.8, 0.7, t, 18, WHITE, True, anchor=MSO_ANCHOR.MIDDLE)
    text(s, x + 0.2, y + 1.05, 2.5, 1.1, b, 15, MUTED)
img(s, A / '12_Alarm' / 'siren.png', 10.2, 4.45, 2.4, 2.0)

# ===================================================================== 6. contoh kejadian
s = slide('Contoh: pekerja masuk tanpa helm', 'Alur kerja')
rect(s, 0.9, 3.55, 11.6, 0.08, MUTED)
ev = [(0.9, '0 dtk', 'Pekerja masuk tanpa helm', RED),
      (3.6, '±4 dtk', 'Pelanggaran dipastikan: buzzer bunyi 3 dtk, insiden dibuat', ORG),
      (6.5, '±34 dtk', 'Belum pakai helm: buzzer bunyi ke-2 (maks. 2 kali)', ORG),
      (9.4, 'Pakai helm', 'Beberapa detik kemudian insiden selesai otomatis', GREEN)]
for x, t, b, c in ev:
    rect(s, x + 0.95, 3.38, 0.42, 0.42, c, shape=MSO_SHAPE.OVAL)
    text(s, x, 2.3, 2.4, 0.6, t, 26, c, True, align=PP_ALIGN.CENTER)
    text(s, x, 4.05, 2.4, 1.5, b, 16, WHITE, align=PP_ALIGN.CENTER)
rect(s, 0.9, 5.65, 11.6, 1.05, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.1)
img(s, A / '12_Alarm' / 'mute.png', 1.1, 5.75, 0.85, 0.85)
text(s, 2.1, 5.72, 10.2, 0.9, [[('Tombol di node ditekan: ', {'bold': True, 'color': YEL}),
                                ('buzzer langsung berhenti, deteksi dan pencatatan insiden tetap berjalan.', {})]],
     17, WHITE, anchor=MSO_ANCHOR.MIDDLE)
text(s, 0.9, 1.6, 11, 0.5, 'Angka dari setelan decision engine yang dipakai sekarang.', 15, MUTED)

# ===================================================================== 7. node (wiring)
s = slide('Node kamera: ESP32-S3 dengan sensor dan aktuator', 'IoT / WSN', GREEN)
img(s, R / 'wiring-node-foto.png', 0.55, 1.5, 12.25, 5.45)

# ===================================================================== 8. jaringan
s = slide('Tiga node dan STB tersambung ke satu router Wi-Fi', 'IoT / WSN', GREEN)
rect(s, 0.55, 1.65, 6.2, 5.1, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.04)
img(s, A / '06_Infrastructure' / 'router.png', 1.0, 4.45, 1.9, 1.2)
text(s, 0.75, 5.7, 2.4, 0.7, ['Router Tenda N300', 'Wi-Fi 2,4 GHz'], 14, GREEN, True, align=PP_ALIGN.CENTER, spacing=0)
img(s, A / '06_Infrastructure' / 'stb.png', 4.35, 4.55, 1.9, 1.05)
text(s, 3.95, 5.7, 2.7, 0.7, ['STB (gateway)', 'sink node'], 14, BLUE, True, align=PP_ALIGN.CENTER, spacing=0)
arrow(s, 3.0, 5.05, 4.25, 5.05, BLUE, 3)
arrow(s, 4.25, 5.3, 3.0, 5.3, BLUE, 3)
text(s, 3.05, 4.65, 1.15, 0.4, 'LAN', 13, MUTED, True, align=PP_ALIGN.CENTER)
for i, nm in enumerate(['cam-1', 'cam-2', 'cam-3']):
    x = 0.85 + i * 2.0
    img(s, A / '05_Node_Concept' / 'enclosed_node.png', x, 1.85, 1.6, 1.35)
    text(s, x, 3.2, 1.6, 0.4, nm, 15, GREEN, True, align=PP_ALIGN.CENTER)
    arrow(s, x + 0.8, 3.6, 1.95, 4.4, GREEN, 2.5)
img(s, A / '07_Communication' / 'wifi.png', 0.75, 3.55, 0.6, 0.6)
text(s, 7.1, 1.7, 5.7, 5.0, ['cam-1..3 Wi-Fi ke router Tenda N300; STB juga tersambung ke router itu',
                             'Node ↔ STB lewat WebSocket di jaringan lokal',
                             'Token unik per node, ditolak kalau salah',
                             'Heartbeat tiap 5 detik; sambung ulang otomatis',
                             'Gateway dicari otomatis (mDNS), tanpa ketik IP',
                             'Perintah buzzer dikirim balik dari STB ke node'], 19, WHITE, bullet=True, spacing=10)

# ===================================================================== 9. kenapa lewat STB
s = slide('Lewat STB, kamera mengirim 10× lebih banyak foto', 'IoT / WSN', BLUE)
rect(s, 0.55, 1.7, 5.9, 2.6, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
text(s, 0.8, 1.85, 5.4, 0.5, 'Langsung ESP → cloud (24 Nov)', 17, MUTED, True)
text(s, 0.8, 2.35, 5.4, 1.2, '1–1,5 fps', 60, RED, True)
text(s, 0.8, 3.65, 5.4, 0.5, 'per kamera, lewat internet', 15, MUTED)
rect(s, 6.85, 1.7, 5.9, 2.6, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
text(s, 7.1, 1.85, 5.4, 0.5, 'ESP → router → STB → cloud (2 Des)', 17, MUTED, True)
text(s, 7.1, 2.35, 5.4, 1.2, '12–15 fps', 60, GREEN, True)
text(s, 7.1, 3.65, 5.4, 0.5, 'per kamera, 3 kamera bersamaan', 15, MUTED)
text(s, 0.55, 4.6, 12.2, 2.3, ['STB = edge gateway (model IoT ITU-T Y.2060 [8]; fog computing IEEE 1934 [9])',
                               'Node cukup bicara ke LAN; satu koneksi kuat dari STB ke cloud',
                               'Keputusan alarm dan data insiden ada di STB, dekat dengan node',
                               'Node, token, dan setelan dikelola dari satu tempat (SGSM)'], 19, WHITE, bullet=True,
     spacing=8)

# ===================================================================== 10. dikelola dari jauh
s = slide('Node dikelola dari jauh lewat web SGSM di STB', 'IoT / WSN', BLUE)
img(s, R / 'sgsm' / 'desk-node.png', 0.55, 1.6, 7.6, 5.2)
text(s, 8.45, 1.7, 4.4, 5.2, ['Setelan dikirim STB, node melapor balik nilai yang benar-benar dipakai',
                              'Update firmware lewat Wi-Fi (OTA); kembali ke versi lama kalau gagal',
                              'Safe mode kalau node restart berulang',
                              'Atur relay (mulai 10 ms), OLED, dan sensor kamera',
                              'Login, HTTPS, hanya dari LAN'], 18, WHITE, bullet=True, spacing=10)

# ===================================================================== 11. hasil uji IoT
s = slide('Tiga node stabil 13–15 fps lewat STB', 'IoT / WSN  •  hasil uji', GREEN)
rows = [('Node', 'Sensor', 'fps', 'Ukuran foto'), ('cam-1', 'OV5640', '14,4', '9,0 KB'),
        ('cam-2', 'OV5640', '13,4', '12,1 KB'), ('cam-3', 'OV2640', '15,0', '7,9 KB')]
tbl = s.shapes.add_table(4, 4, Inches(0.55), Inches(1.75), Inches(7.2), Inches(2.6)).table
for r, row in enumerate(rows):
    for c, v in enumerate(row):
        cell = tbl.cell(r, c)
        cell.text = v
        cell.fill.solid()
        cell.fill.fore_color.rgb = rgb(GREEN if r == 0 else STEEL)
        p = cell.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        p.runs[0].font.size, p.runs[0].font.name = Pt(20), FONT
        p.runs[0].font.bold = r == 0
        p.runs[0].font.color.rgb = rgb(NAVY if r == 0 else WHITE)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
text(s, 0.55, 4.5, 7.2, 0.5, 'Uji 2 Des 2026, Wi-Fi "Server", 60 detik per node.', 14, MUTED)
for i, (big, lab, c) in enumerate([('±385 ms', 'foto tiba di STB → hasil YOLO kembali (p50)', PURPLE),
                                   ('2,4 %', 'beban decision engine (1 core STB), RAM 32 MB', BLUE)]):
    y = 1.75 + i * 2.0
    rect(s, 8.15, y, 4.6, 1.8, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    text(s, 8.35, y + 0.12, 4.2, 0.8, big, 38, c, True)
    text(s, 8.35, y + 0.95, 4.2, 0.8, lab, 15, MUTED)
img(s, R / 'viewer-real-3cam.png', 0.55, 5.05, 7.2, 1.85)

# ===================================================================== 12. model AI
s = slide('Model YOLO11s dilatih sendiri untuk orang, helm, dan rompi', 'AI', PURPLE)
img(s, R / 'viewer-real-3cam.png', 0.55, 1.6, 6.6, 5.2)
for i, (big, lab) in enumerate([('3 kelas', 'orang, helm, rompi'), ('3258 & 1949', 'gambar dataset (2 versi)'),
                                ('93,96 % / 97,44 %', 'mAP50 model v3 / v1, set validasi Roboflow [10]'),
                                ('±150 ms', 'per foto di cloud (OpenVINO, CPU)')]):
    y = 1.6 + i * 1.32
    rect(s, 7.5, y, 5.3, 1.17, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    text(s, 7.7, y + 0.08, 5.0, 0.6, big, 26, YEL, True)
    text(s, 7.7, y + 0.68, 5.0, 0.45, lab, 15, MUTED)

# ===================================================================== 13. pre-processing
s = slide('Pre-processing: gambar disiapkan seperti data latih', 'AI', PURPLE)
pre = [('Sensor', 'anti-kedip lampu 50 Hz', 'input.png'), ('VGA 640×480', 'dari kamera, tanpa resize', 'resize.png'),
       ('Letterbox 640', 'tambah tepi abu-abu (114)', 'letterbox.png'), ('BGR → RGB', 'urutan warna model', 'rgb_channels.png'),
       ('Normalisasi', 'nilai piksel ÷ 255', 'tensor.png')]
for i, (t, b, f) in enumerate(pre):
    x = 0.55 + i * 2.5
    rect(s, x, 1.75, 2.25, 3.0, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
    img(s, A / '08_Preprocessing' / f, x + 0.25, 1.95, 1.75, 1.2)
    text(s, x + 0.1, 3.25, 2.05, 0.5, t, 18, WHITE, True, align=PP_ALIGN.CENTER)
    text(s, x + 0.1, 3.8, 2.05, 0.9, b, 14, MUTED, align=PP_ALIGN.CENTER)
    if i < 4:
        arrow(s, x + 2.27, 3.25, x + 2.48, 3.25, PURPLE, 2.5)
rect(s, 0.55, 5.1, 12.2, 1.6, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
text(s, 0.8, 5.2, 11.8, 1.45, [[('Sengaja tidak dipakai: ', {'bold': True, 'color': YEL}),
                                ('CLAHE, denoise, normalisasi mean/std.', {})],
                               'Model dilatih tanpa langkah itu, jadi menambahkannya justru membuat gambar berbeda '
                               'dari data latih.'], 17, WHITE)

# ===================================================================== 14. post-processing
s = slide('Post-processing: kotak YOLO jadi keputusan per orang', 'AI', PURPLE)
post = [('Kotak YOLO', 'NMS, keyakinan ≥ 0,25, cek ketajaman (cloud)', PURPLE),
        ('Nomor tetap', 'tiap orang diberi ID antar foto (tracker)', BLUE),
        ('Pasangkan', 'helm ke kepala, rompi ke badan pemiliknya', BLUE),
        ('Keputusan', 'PAKAI / TIDAK PAKAI / TIDAK BISA DINILAI', ORG)]
for i, (t, b, c) in enumerate(post):
    x = 0.55 + i * 3.12
    card(s, x, 1.75, 2.85, 2.6, t, b, c, size=16, title_size=20)
    if i < 3:
        arrow(s, x + 2.88, 3.05, x + 3.09, 3.05, MUTED, 2.5)
img(s, A / '10_Overlay' / 'association.png', 0.55, 4.65, 3.0, 2.15)
text(s, 3.8, 4.7, 9.0, 2.2, ['Helm yang dipegang atau ditaruh di meja = TIDAK PAKAI',
                             'Orang terlalu kecil, buram, atau tertutup = TIDAK BISA DINILAI (tidak dibunyikan)',
                             'Semua status disimpan di STB; cloud hanya mendeteksi'], 18, WHITE, bullet=True, spacing=8)

# ===================================================================== 15. konfirmasi waktu
s = slide('Satu foto salah tidak memicu alarm', 'AI  •  decision engine', BLUE)
for i, (big, lab, c) in enumerate([('4 detik', 'jendela konfirmasi (7 detik saat kamera lambat)', BLUE),
                                   ('≥ 80 %', 'foto TIDAK PAKAI → dinyatakan melanggar', RED),
                                   ('≥ 90 %', 'foto PAKAI → aman lagi', GREEN)]):
    x = 0.55 + i * 4.15
    rect(s, x, 1.75, 3.9, 2.3, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    text(s, x + 0.25, 1.9, 3.5, 1.0, big, 44, c, True)
    text(s, x + 0.25, 2.95, 3.5, 1.0, lab, 16, MUTED)
img(s, A / '12_Alarm' / 'timer.png', 0.7, 4.5, 1.6, 1.6)
text(s, 2.6, 4.4, 10.2, 2.4, ['1 kamera = 1 insiden, walau ada beberapa orang melanggar',
                              'Buzzer 3 detik, diulang setelah 30 detik, maksimal 2 kali',
                              'Kamera mati di tengah insiden: insiden ditahan, ditutup "tidak terverifikasi" '
                              'setelah 10 menit'], 18, WHITE, bullet=True, spacing=8)

# ===================================================================== 16. hasil uji AI
s = slide('Hasil uji AI: simulasi sudah lolos, uji dengan orang menyusul', 'AI  •  hasil uji', PURPLE)
for i, (big, lab, c) in enumerate([('0', 'alarm palsu pada 5–15 fps (simulasi)', GREEN),
                                   ('±3,5 dtk', 'dari pelanggaran sampai alarm (simulasi)', YEL)]):
    y = 1.75 + i * 2.1
    rect(s, 0.55, y, 5.6, 1.9, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    text(s, 0.8, y + 0.1, 5.2, 1.0, big, 48, c, True)
    text(s, 0.8, y + 1.15, 5.2, 0.6, lab, 16, MUTED)
rect(s, 0.55, 6.0, 5.6, 0.8, STEEL, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.15)
text(s, 0.75, 6.05, 5.3, 0.7, 'Berikutnya: 10 skenario uji dengan orang sungguhan', 16, WHITE, True,
     anchor=MSO_ANCHOR.MIDDLE)
img(s, R / 'viewer-people.png', 6.6, 1.6, 2.8, 5.2)
text(s, 9.7, 1.75, 3.1, 4.5, ['Contoh deteksi nyata dari kamera node', 'Kotak orang, helm, dan rompi dari YOLO11s',
                              'Angka di kiri dari simulasi, bukan uji lapangan'], 16, WHITE, bullet=True, spacing=10)

# ===================================================================== 16b. validasi
s = slide('Validasi: yang sudah terbukti dan yang belum', 'Validasi', YEL)
rows = [('Yang diuji', 'Cara', 'Hasil', 'Status'),
        ('Model mengenali helm, rompi, orang', 'mAP50 di set validasi (3258 gambar)', '93,96 %', 'SUDAH'),
        ('Kamera kirim cukup cepat', 'uji 60 dtk per node, 2 Des', '13,4–15,0 fps', 'SUDAH'),
        ('Waktu respon sistem', 'foto tiba di STB → hasil YOLO', '±385 ms (p50)', 'SUDAH'),
        ('Alarm tidak salah bunyi', 'simulasi 5–15 fps', '0 alarm palsu', 'SIMULASI'),
        ('Di lapangan dengan orang', '10 skenario uji', '–', 'BELUM'),
        ('Kepatuhan APD naik', 'bandingkan sebelum / sesudah', '–', 'BELUM')]
tbl = s.shapes.add_table(len(rows), 4, Inches(0.55), Inches(1.6), Inches(12.2), Inches(3.9)).table
for c, wd in enumerate((3.9, 3.9, 2.3, 2.1)):
    tbl.columns[c].width = Inches(wd)
stat = {'SUDAH': GREEN, 'SIMULASI': YEL, 'BELUM': RED}
for r, row in enumerate(rows):
    for c, v in enumerate(row):
        cell = tbl.cell(r, c)
        cell.text = v
        cell.fill.solid()
        cell.fill.fore_color.rgb = rgb(YEL if r == 0 else STEEL)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        para = cell.text_frame.paragraphs[0]
        run = para.runs[0]
        run.font.size, run.font.name = Pt(16), FONT
        run.font.bold = r == 0 or c == 3
        run.font.color.rgb = rgb(NAVY if r == 0 else (stat.get(v, WHITE) if c == 3 else WHITE))
text(s, 0.55, 5.7, 12.2, 1.2, ['Metode yang sama sudah divalidasi peneliti lain: YOLO untuk helm + rompi, 72,3 % mAP, '
                               '11 fps [6]; deteksi pekerja tanpa helm dari CCTV [7]',
                               'Angka model dari Roboflow (pbl26-mralb/3); angka sistem dari log uji proyek [10]'],
     15, WHITE, bullet=True, spacing=4)

# ===================================================================== 17. mobile
s = slide('Aplikasi Android untuk PIC di lapangan', 'Mobile', ORG)
card(s, 0.55, 1.7, 4.0, 5.05, 'Pengguna', ['PIC / penanggung jawab area', 'Mandor', 'Kepala lab', 'Dosen'], ORG,
     icon=A / '14_Courses' / 'mobile.png', size=18)
card(s, 4.8, 1.7, 4.4, 5.05, 'Fitur', ['Daftar insiden + foto bukti', 'Status setiap kamera',
                                       'Bisukan buzzer dari jauh', 'Notifikasi insiden baru',
                                       'Setelan notifikasi WhatsApp'], ORG, icon=A / '12_Alarm' / 'bell.png', size=18)
img(s, A / '03_Problem_Solution' / 'notification.png', 9.45, 1.9, 3.5, 4.1)
text(s, 9.45, 6.2, 3.5, 0.6, 'Status: dalam pengerjaan', 16, YEL, True, align=PP_ALIGN.CENTER)

# ===================================================================== 18. alur data aplikasi
s = slide('Aplikasi mengambil data dari decision engine lewat API', 'Mobile', ORG)
for i, (t, b, c, ic) in enumerate([('Aplikasi Android', 'login PIC, daftar insiden, mute', ORG,
                                    A / '06_Infrastructure' / 'phone.png'),
                                   ('API', 'di STB atau VPS (belum diputuskan)', BLUE, A / '06_Infrastructure' / 'server.png'),
                                   ('Decision engine', 'insiden, status kamera, buzzer', BLUE,
                                    A / '06_Infrastructure' / 'stb.png')]):
    x = 0.55 + i * 4.2
    card(s, x, 1.9, 3.75, 2.9, t, b, c, icon=ic, size=17, title_size=20)
    if i < 2:
        arrow(s, x + 3.8, 3.1, x + 4.15, 3.1, MUTED, 3)
        arrow(s, x + 4.15, 3.6, x + 3.8, 3.6, MUTED, 3)
text(s, 0.55, 5.15, 12.2, 1.7, ['Notifikasi dikirim saat insiden baru dibuat atau selesai',
                                'Perintah mute dari aplikasi diteruskan ke node yang sedang berbunyi'], 18, WHITE,
     bullet=True, spacing=8)
text(s, 0.55, 6.55, 12, 0.4, 'Rencana; backend dan detail API menyusul.', 14, MUTED)

# ===================================================================== 19. kesimpulan
s = slide('Kesimpulan dan pengembangan', 'Penutup')
for i, (t, b, c, ic) in enumerate([('IoT / WSN', '3 node stabil 13–15 fps lewat STB; dikelola dan di-update dari jauh',
                                    GREEN, A / '14_Courses' / 'iot.png'),
                                   ('AI', 'Model helm & rompi + konfirmasi waktu; simulasi tanpa alarm palsu',
                                    PURPLE, A / '14_Courses' / 'ai.png'),
                                   ('Mobile', 'Aplikasi PIC untuk insiden, status kamera, dan mute (dalam pengerjaan)',
                                    ORG, A / '14_Courses' / 'mobile.png')]):
    card(s, 0.55 + i * 4.15, 1.7, 3.9, 2.85, t, b, c, icon=ic, size=16, title_size=22)
text(s, 0.55, 4.85, 12, 0.45, 'Pengembangan berikutnya', 18, YEL, True)
text(s, 0.55, 5.3, 12.2, 1.6, ['Uji lapangan 10 skenario dengan orang  •  node dalam kotak  •  notifikasi WhatsApp',
                               'Backend aplikasi  •  tracking ByteTrack di cloud'], 18, WHITE, bullet=True, spacing=6)

# ===================================================================== 19b. referensi
s = slide('Daftar referensi', 'Referensi')
text(s, 0.55, 1.5, 12.3, 5.4, [
    '[1]  UU RI No. 1 Tahun 1970 tentang Keselamatan Kerja, Pasal 12 huruf b dan Pasal 14 huruf c.',
    '[2]  Permenakertrans No. PER.08/MEN/VII/2010 tentang Alat Pelindung Diri.',
    '[3]  ANTARA via VOI (12 Jan 2026). Menaker Yassierli: 319.224 kasus kecelakaan kerja tahun 2024. '
    'voi.id/en/economy/550486',
    '[4]  ILO (2023). A call for safer and healthier working environments. Jenewa: ILO.',
    '[5]  Kim S.C., Ro Y.S., Shin S.D., Kim J.Y. (2016). Preventive effects of safety helmets on traumatic brain injury '
    'after work-related falls. IJERPH 13(11):1063.',
    '[6]  Nath N.D., Behzadan A.H., Paal S.G. (2020). Deep learning for site safety: real-time detection of personal '
    'protective equipment. Automation in Construction 112:103085.',
    '[7]  Fang Q., Li H., Luo X., dkk. (2018). Detecting non-hardhat-use by a deep learning method from far-field '
    'surveillance videos. Automation in Construction 85:1–9.',
    '[8]  ITU-T Y.2060 (2012). Overview of the Internet of Things.',
    '[9]  IEEE 1934-2018. Standard for adoption of OpenFog reference architecture for fog computing.',
    '[10] Data proyek SafeGuard APD: model Roboflow pbl26-mralb/3; log uji node dan STB, 2 Des 2026.'],
     14, WHITE, spacing=5)

# ===================================================================== 20. terima kasih
s = slide('', num=False)
text(s, 0.55, 2.3, 12.2, 1.4, 'Terima kasih', 66, WHITE, True, align=PP_ALIGN.CENTER)
text(s, 0.55, 3.75, 12.2, 0.6, 'Sesi tanya jawab', 26, YEL, True, align=PP_ALIGN.CENTER)
img(s, A / '01_Workers' / 'complete.png', 6.1, 4.6, h=2.5)

# ===================================================================== cadangan
s = slide('Cadangan: kenapa SafeGuard termasuk IoT', 'Cadangan tanya jawab', MUTED)
text(s, 0.55, 1.7, 12.2, 5.0, ['Ada benda fisik yang terhubung jaringan: kamera (sensor) dan buzzer (aktuator) di node',
                               'Data dikirim lewat Wi-Fi (router) ke gateway STB, diolah, lalu ada aksi balik ke '
                               'benda fisik (buzzer)',
                               'Susunannya sama dengan model referensi IoT ITU-T Y.2060: perangkat → gateway → '
                               'layanan/aplikasi',
                               'STB sebagai edge/fog node (IEEE 1934) mengurangi beban internet dan menjaga keputusan '
                               'dekat dengan node'], 20, WHITE, bullet=True, spacing=12)
s = slide('Cadangan: keamanan sistem', 'Cadangan tanya jawab', MUTED)
text(s, 0.55, 1.7, 12.2, 5.0, ['Token unik per node; node dengan token salah ditolak gateway',
                               'SGSM memakai login dan HTTPS, hanya bisa dibuka dari LAN',
                               'Password dan token disimpan terpisah dari kode',
                               'Update firmware lewat Wi-Fi; kalau gagal, node kembali ke versi lama'], 20, WHITE,
     bullet=True, spacing=12)

prs.save(OUT)
print(OUT, len(prs.slides), 'slides')
