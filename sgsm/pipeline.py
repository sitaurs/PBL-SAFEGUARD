"""Pre- and post-processing settings (SGSM page "Pre & post-processing").

The STB is the control plane: every setting lives here (sgsm.db, kv "pipeline"), global with
optional per-camera overrides. The page shows the steps in processing order (camera -> image for
the AI -> detection -> judging PPE per person -> time confirmation -> alarm); each field says in
plain words what it does. Where a setting takes effect:
  now-sbx  pushed to the sbx server by SGSM (and pushed again when the server differs)
  fw21     node camera sensor (OV2640 or OV5640): sent to every node on firmware 2.1+ through the gateway
  engine   decision engine on the STB (engine/service.py), re-read from pipeline.json when it changes
Setting keys are stable: pipeline.json and the engine use them.
"""
import copy
import json
import os
import time
from pathlib import Path

APPLIES = {
    'now-sbx': 'Langsung berlaku (dikirim ke sbx)',
    'fw21': 'Dikirim ke node (firmware 2.1 ke atas)',
    'engine': 'Dikirim ke decision engine di SBX' if os.environ.get('SGSM_ENGINE_LOCATION') == 'sbx' else 'Langsung berlaku (decision engine di STB)',
}
SENSORS = ('OV2640', 'OV5640')


def F(key, label, type_, default, lo=None, hi=None, step=None, unit='', options=None, hint='', more='',
      level='main', scope='both', pct=False, short=None, applies=None, sensor_range=None):
    return {'key': key, 'label': label, 'type': type_, 'default': default, 'min': lo, 'max': hi, 'step': step,
            'unit': unit, 'options': options, 'hint': hint, 'more': more, 'level': level, 'scope': scope,
            'readonly': False, 'pct': pct, 'short': short or label, 'applies': applies,
            'sensor_range': sensor_range}


TABLE_COLS = [  # (column, short label, helmet default, vest default, min, max, step, pct, level, hint)
    ('window_n', 'Jendela, kamera normal', 4, 3, 2, 10, 1, False, 'main', 'Berapa detik terakhir yang dinilai.'),
    ('window_d', 'Jendela, kamera lambat', 7, 6, 3, 20, 1, False, 'main', 'Dipakai saat fps di bawah batas normal.'),
    ('ratio', 'Melanggar kalau TIDAK PAKAI ≥', 0.8, 0.8, 0.5, 1, 0.05, True, 'main', ''),
    ('recover_ratio', 'Aman lagi kalau PAKAI ≥', 0.9, 0.9, 0.5, 1, 0.05, True, 'main', ''),
    ('valid_n', 'Detik terisi minimal, normal', 4, 3, 1, 10, 1, False, 'adv', 'Detik tanpa foto yang bisa dinilai tidak dihitung.'),
    ('valid_d', 'Detik terisi minimal, lambat', 6, 5, 1, 20, 1, False, 'adv', ''),
    ('recover_n', 'Lama bukti aman lagi, normal', 2, 2, 1, 10, 1, False, 'adv', ''),
    ('recover_d', 'Lama bukti aman lagi, lambat', 5, 5, 1, 20, 1, False, 'adv', ''),
]
TEMPORAL_TABLE = [
    F(f'temporal.{kind}.{col}', f'{name}, {short[0].lower()}{short[1:].rstrip(" ≥")}', 'float' if pct else 'int',
      d_h if kind == 'helmet' else d_v,
      lo, hi, step, '' if pct else 'dtk', pct=pct, short=short, level=level, hint=hint)
    for kind, name in (('helmet', 'Helm'), ('vest', 'Rompi'))
    for col, short, d_h, d_v, lo, hi, step, pct, level, hint in TABLE_COLS
]

STEPS = [
    {'id': 'kamera', 'part': 'pre', 'title': 'Kamera & sensor', 'where': 'node',
     'lead': 'Node memotret. Chip sensor mengatur cahaya dan warna, lalu gambar dikompres menjadi JPEG dan '
             'dikirim ke STB.',
     'sections': [
         {'title': 'Gambar yang dikirim node', 'applies': 'now-sbx',
          'note': 'Kosong = tidak diubah, kamera memakai nilai yang sedang jalan.',
          'fields': [
              F('frame.framesize', 'Ukuran gambar', 'enum', None,
                options=[['QVGA', 'QVGA 320×240'], ['VGA', 'VGA 640×480 (disarankan)'], ['SVGA', 'SVGA 800×600']],
                hint='VGA sudah pas dengan ukuran input AI (640), jadi tidak perlu diperkecil lagi.',
                more='SVGA diperkecil lagi ke 640 di sbx, jadi detail tambahannya terbuang, sementara filenya lebih '
                     'besar dan membebani Wi-Fi. QVGA terlalu kecil untuk orang yang agak jauh.'),
              F('frame.quality', 'Kualitas JPEG', 'int', None, 6, 40, 1,
                hint='Angka kecil = gambar lebih bagus, file lebih besar. 10–14 biasa dipakai.'),
              F('frame.mode', 'Laju foto', 'enum', None,
                options=[['auto', 'Otomatis (ikut kemampuan sbx dan Wi-Fi)'], ['manual', 'Tetap']],
                hint='Pilih "Tetap" untuk menguji perilaku di fps tertentu, misalnya 1 fps.'),
              F('frame.fps', 'fps', 'float', None, 1, 20, 0.5, 'fps',
                hint='Otomatis: batas atas. Tetap: fps yang dipakai.'),
          ]},
         {'title': 'Sensor kamera', 'applies': 'fw21', 'sensor': True,
          'note': 'Dikerjakan chip sensor, CPU ESP32 tidak terbebani. Berlaku untuk OV2640 dan OV5640.',
          'fields': [
              F('sensor.banding', 'Anti-kedip lampu', 'enum', '50',
                options=[['50', '50 Hz (listrik PLN)'], ['60', '60 Hz'], ['auto', 'Deteksi otomatis'], ['off', 'Mati']],
                hint='Mencegah garis terang-gelap dari lampu. Di Indonesia pakai 50 Hz.',
                more='Lampu PLN berkedip 100 kali per detik. Sensor membulatkan waktu exposure ke kelipatan 10 ms '
                     'supaya kedipan tidak terekam. Tanpa firmware 2.1: OV2640 memakai 60 Hz, OV5640 sudah 50 Hz. '
                     'Deteksi otomatis bekerja penuh di OV5640; OV2640 hanya punya mode otomatis sederhana.'),
              F('sensor.ae_level', 'Kecerahan otomatis', 'int', 0, -5, 5, 1,
                hint='Minus = lebih gelap tapi blur gerak berkurang. Plus = lebih terang.',
                more='OV2640 menerima −2 sampai +2 (nilai di luar itu dibatasi), OV5640 −5 sampai +5.',
                sensor_range={'OV2640': [-2, 2], 'OV5640': [-5, 5]}),
              F('sensor.gainceiling', 'Penguatan maksimal', 'enum', 'default',
                options=[['default', 'Bawaan sensor'], *[[v, v] for v in ('2x', '4x', '8x', '16x', '32x', '64x', '128x')]],
                level='adv',
                hint='Tinggi = ruang redup lebih terang, tapi bintik noise bertambah. OV5640 paling tinggi 64x.',
                more='"Bawaan sensor" = nilai driver: OV2640 8x, OV5640 ±15,5x. Angka lain dipakai sama untuk kedua sensor.'),
              F('sensor.aec2', 'Mode cahaya redup', 'bool', False, level='adv',
                hint='Membantu di ruang gelap.',
                more='OV2640: exposure otomatis versi DSP, bisa menambah blur gerak. OV5640: mode malam, fps bisa '
                     'turun saat gelap.'),
              F('sensor.wb_mode', 'Warna (white balance)', 'enum', 'auto',
                options=[['auto', 'Otomatis'], ['sunny', 'Matahari'], ['cloudy', 'Mendung'],
                         ['office', 'Lampu kantor (neon)'], ['home', 'Lampu rumah (kuning)']], level='adv',
                hint='Biarkan otomatis, kecuali warna rompi terlihat bergeser.'),
              F('sensor.lenc', 'Koreksi pinggir gambar', 'bool', True, level='adv',
                hint='Meratakan pinggir gambar yang lebih gelap dari tengah.'),
          ]},
     ],
     'terms': 'Auto exposure (AEC), auto gain (AGC), auto white balance (AWB), anti-banding 50 Hz '
              '(sampling dan aliasing kedip lampu, PSD P3), kompresi JPEG (kuantisasi DCT).'},
    {'id': 'gambar', 'part': 'pre', 'title': 'Gambar untuk AI', 'where': 'STB + sbx',
     'lead': 'Khusus OV2640, STB mengangkat bagian gelap sambil menjaga area terang. '
             'Gambar hasilnya dipakai untuk preview dan dikirim ke YOLO. Sensor lain diteruskan apa adanya. '
             'Di sbx, gambar disiapkan menjadi masukan model.',
     'chain': [
         ['Terangkan OV2640 di STB', 'Koreksi luminansi ringan, warna dan resolusi dipertahankan. '
                                    'Area lampu yang sudah putih tidak dapat dipulihkan.'],
         ['Buka JPEG', 'Menjadi kumpulan piksel, nilai 0–255.'],
         ['Ubah ukuran ke 640×640', 'Diperkecil dengan perbandingan sisi tetap. Sisa tempat diisi abu-abu. '
                                   'VGA 640×480 tidak diperkecil, hanya diberi pita abu-abu 80 px di atas dan bawah.'],
         ['Urutan warna', 'BGR (urutan OpenCV) dibalik menjadi RGB.'],
         ['Normalisasi', 'Setiap nilai piksel dibagi 255, jadi 0–1.'],
     ],
     'not_used': [
         ['CLAHE, denoise, atau sharpen tambahan',
          'Tidak diterapkan. OV2640 hanya mendapat koreksi bagian gelap di STB; '
          'pengaruhnya terhadap akurasi model perlu dinilai dengan objek APD.'],
         ['Normalisasi mean/std (gaya ImageNet)', 'YOLO memang dilatih hanya dengan pembagian 255.'],
         ['Gambar hitam-putih', 'Warna dibutuhkan, misalnya untuk rompi.'],
     ],
     'sections': [],
     'terms': 'Letterbox resize (interpolasi bilinear, padding 114), konversi ruang warna BGR→RGB, normalisasi '
              'min-max ke [0, 1], tensor NCHW float32 (1×3×640×640).'},
    {'id': 'deteksi', 'part': 'post', 'title': 'Hasil deteksi', 'where': 'sbx + STB',
     'lead': 'YOLO memberi kotak orang, helm, dan rompi. Kotak yang terlalu lemah atau dobel dibuang, lalu setiap '
             'orang diberi nomor supaya bisa diikuti dari foto ke foto.',
     'sections': [
         {'title': 'Saring kotak dari YOLO', 'applies': 'now-sbx', 'note': 'Untuk semua kamera.',
          'fields': [
              F('sbx.conf', 'Keyakinan minimal kotak', 'float', 0.25, 0.05, 0.6, 0.01, scope='global',
                hint='Kotak di bawah ini dibuang. Sengaja rendah: penilaian helm yang sebenarnya ada di langkah 4.'),
              F('sbx.iou', 'Batas tumpang tindih', 'float', 0.5, 0.3, 0.9, 0.05, scope='global', level='adv',
                hint='Dua kotak sejenis yang bertumpuk lebih dari ini dianggap satu benda.',
                more='Terlalu rendah: dua orang yang berdempetan bisa terbaca satu orang.'),
          ]},
         {'title': 'Nomor tetap untuk setiap orang', 'applies': 'engine',
          'fields': [
              F('track.lost_s', 'Dianggap pergi setelah tidak terlihat', 'float', 3.0, 1, 10, 0.5, 'dtk',
                hint='Kalau orang muncul lagi setelah itu, ia dapat nomor baru.'),
              F('track.lost_s_low', 'Sama, saat kamera lambat', 'float', 5.0, 2, 15, 0.5, 'dtk', level='adv'),
              F('track.activation', 'Keyakinan minimal orang baru', 'float', 0.5, 0.3, 0.9, 0.05, level='adv',
                hint='Lebih tinggi = lebih sedikit "orang hantu".'),
              F('track.min_frames', 'Harus terlihat di', 'int', 2, 1, 5, 1, 'foto', level='adv',
                hint='Orang yang hanya muncul di satu foto diabaikan.'),
              F('track.min_iou', 'Pergeseran yang masih dianggap orang sama', 'float', 0.2, 0.05, 0.5, 0.05,
                level='adv', hint='Lebih rendah membantu saat kamera lambat, karena orang sudah pindah jauh.'),
          ]},
     ],
     'terms': 'Confidence threshold, Non-Maximum Suppression (IoU), multi-object tracking. Sementara: tracker IoU '
              'berbasis waktu di STB; ByteTrack di sbx menyusul.'},
    {'id': 'penilaian', 'part': 'post', 'title': 'Penilaian APD per orang', 'where': 'STB', 'figure': 'regions',
     'lead': 'Untuk setiap orang di setiap foto, sistem menentukan: PAKAI, TIDAK PAKAI, atau TIDAK BISA DINILAI. '
             'Yang tidak bisa dinilai tidak pernah memicu alarm.',
     'sections': [
         {'title': 'Seberapa yakin', 'applies': 'engine',
          'fields': [
              F('det.ppe_conf', 'Helm/rompi dihitung PAKAI mulai', 'float', 0.45, 0.25, 0.9, 0.05,
                hint='Keyakinan YOLO untuk helm atau rompi.'),
              F('det.ppe_weak', 'Di bawah itu, masih dianggap ragu sampai', 'float', 0.35, 0.25, 0.9, 0.05,
                hint='Di antara dua angka ini: TIDAK BISA DINILAI, bukan TIDAK PAKAI.'),
              F('det.person_conf', 'Orang dihitung mulai', 'float', 0.5, 0.25, 0.9, 0.05,
                hint='Di bawah ini diabaikan, bisa jadi jaket tergantung atau poster.'),
          ]},
         {'title': 'Kapan orang tidak bisa dinilai', 'applies': 'engine',
          'fields': [
              F('det.min_person_h', 'Tinggi orang minimal', 'int', 120, 40, 300, 10, 'px',
                hint='Orang yang lebih kecil terlalu jauh untuk menilai helm. Diukur pada lebar gambar 640.'),
              F('det.occlusion_max', 'Tertutup orang lain paling banyak', 'float', 0.30, 0.05, 0.8, 0.05, pct=True,
                level='adv'),
              F('det.min_head_px', 'Ukuran kepala minimal', 'int', 24, 8, 64, 2, 'px', level='adv'),
              F('det.edge_px', 'Kepala terpotong kalau dekat tepi atas', 'int', 5, 0, 30, 1, 'px', level='adv'),
              F('det.max_age_s', 'Hasil dari sbx paling lambat', 'float', 2.0, 0.5, 5, 0.5, 'dtk', level='adv',
                hint='Hasil yang datang lebih lambat dari ini tidak dipakai untuk keputusan.'),
          ]},
         {'title': 'Gambar kabur', 'applies': 'engine',
          'fields': [
              F('sbx.sharp', 'Ukur ketajaman setiap orang', 'bool', True, scope='global', applies='now-sbx',
                hint='Diukur di sbx (±1,7 ms per foto). Gambar tidak diubah.'),
              F('det.sharp_min', 'Dianggap kabur di bawah', 'float', 0, 0, 2000, 5,
                hint='0 = mati. Diisi setelah melihat angka "Tajam" di halaman Insiden & APD saat uji.',
                more='Angka ketajaman tergantung kamera, cahaya, dan isi ruangan, jadi tidak ada angka bawaan yang '
                     'cocok untuk semua.'),
          ]},
         {'title': 'Letak helm dan rompi', 'applies': 'engine', 'level': 'adv',
          'fields': [
              F('det.head_frac', 'Area kepala: bagian atas badan', 'float', 0.25, 0.15, 0.4, 0.01, pct=True,
                level='adv', hint='Helm hanya dicari di sini. Helm yang dipegang di tangan tidak dihitung.'),
              F('det.body_from', 'Area rompi: dari', 'float', 0.20, 0.1, 0.4, 0.01, pct=True, level='adv'),
              F('det.body_to', 'Area rompi: sampai', 'float', 0.65, 0.45, 0.9, 0.01, pct=True, level='adv'),
              F('det.assoc_min', 'Skor kecocokan minimal', 'float', 0.65, 0.3, 0.95, 0.05, level='adv',
                hint='Seberapa pas letak helm/rompi dengan area orang itu.'),
              F('det.assoc_margin', 'Pemilik tidak jelas kalau selisih skor di bawah', 'float', 0.15, 0, 0.5, 0.05,
                level='adv', hint='Dua orang berdempetan memperebutkan satu helm: keduanya tidak bisa dinilai.'),
          ]},
     ],
     'terms': 'Class-specific confidence threshold, spatial association (intersection over area + Hungarian '
              'assignment, satu APD untuk satu orang), visibility gating / reject option (UNKNOWN), '
              'variance of Laplacian untuk ketajaman.'},
    {'id': 'waktu', 'part': 'post', 'title': 'Konfirmasi waktu', 'where': 'STB', 'special': 'temporal',
     'lead': 'Satu foto bisa salah. Sistem baru menyatakan melanggar kalau dalam beberapa detik terakhir hampir '
             'semua foto menunjukkan TIDAK PAKAI, dan baru menyatakan aman lagi kalau hampir semua menunjukkan PAKAI.',
     'sections': [
         {'title': 'Atur manual', 'applies': 'engine', 'table': {'rows': [['helmet', 'Helm'], ['vest', 'Rompi']],
                                                                 'cols': [c[0] for c in TABLE_COLS]},
          'fields': TEMPORAL_TABLE},
         {'title': 'Kecepatan kamera', 'applies': 'engine', 'level': 'adv',
          'fields': [
              F('temporal.fps_normal', 'Kamera normal mulai', 'float', 5, 2, 15, 0.5, 'fps', level='adv',
                hint='Di bawah ini kamera dianggap lambat dan jendela yang panjang dipakai.'),
              F('temporal.fps_critical', 'Terlalu lambat di bawah', 'float', 1, 0.2, 3, 0.1, 'fps', level='adv',
                hint='Tidak membuka pelanggaran baru. Insiden yang sedang berjalan tetap dipantau.'),
              F('temporal.min_obs_normal', 'Foto per detik agar detik itu terisi, normal', 'int', 2, 1, 5, 1, 'foto',
                level='adv'),
              F('temporal.min_obs_degraded', 'Sama, saat kamera lambat', 'int', 1, 1, 3, 1, 'foto', level='adv'),
              F('temporal.fresh_s', 'Bukti terakhir paling lama', 'float', 3, 1, 10, 0.5, 'dtk', level='adv',
                hint='Kalau lebih lama dari ini, status ditahan (tidak diputuskan).'),
          ]},
     ],
     'terms': 'Binning 1 detik (resampling, PSD P3), moving average FIR dengan kernel persegi (P5/P9), jendela '
              'adaptif terhadap fps, hysteresis (deadband). Istilah ISA-18.2: alarm delay dan return delay.'},
    {'id': 'alarm', 'part': 'post', 'title': 'Alarm & buzzer', 'where': 'STB',
     'lead': 'Semua pelanggar di satu kamera menjadi satu insiden. Buzzer node bunyi saat insiden dibuka, dan diulang '
             'kalau pelanggaran masih berlangsung.',
     'sections': [
         {'title': 'Buzzer', 'applies': 'engine',
          'note': 'Lama satu kali bunyi diatur per node di halaman Node (sekarang 3 detik).',
          'fields': [
              F('alarm.remind_s', 'Bunyi lagi setelah', 'int', 30, 10, 300, 5, 'dtk'),
              F('alarm.max_cycles', 'Paling banyak bunyi per insiden', 'int', 2, 1, 10, 1, 'kali'),
              F('alarm.hold_s', 'Jeda sebelum insiden baru', 'int', 5, 0, 60, 1, 'dtk', level='adv',
                hint='Setelah insiden selesai. Deteksi tetap berjalan.'),
              F('alarm.cmd_retry_s', 'Kirim ulang perintah ke node tiap', 'int', 2, 1, 10, 1, 'dtk', level='adv'),
              F('alarm.cmd_expire_s', 'Perintah dianggap gagal setelah', 'int', 10, 3, 60, 1, 'dtk', level='adv',
                hint='Node ditandai "alarm tidak terkirim".'),
          ]},
         {'title': 'Kamera putus saat ada insiden', 'applies': 'engine', 'level': 'adv',
          'fields': [
              F('alarm.stale_notice_s', 'Dicatat gangguan setelah', 'int', 30, 10, 600, 5, 'dtk', level='adv'),
              F('alarm.stale_close_min', 'Insiden ditutup setelah', 'int', 10, 1, 120, 1, 'mnt', level='adv',
                hint='Ditutup sebagai "tidak terverifikasi", tidak pernah sebagai aman.'),
          ]},
     ],
     'terms': 'Incident aggregation, deduplication, re-alarm (ISA-18.2), alarm silencing (mute), '
              'idempotent command.'},
]

FIELDS = {}
if os.environ.get('SGSM_ENGINE_LOCATION') == 'sbx':
    for step in STEPS:
        if step.get('where') == 'STB':
            step['where'] = 'SBX'
for _step in STEPS:
    for _sec in _step['sections']:
        for _f in _sec['fields']:
            _f['applies'] = _f['applies'] or _sec['applies']
            _f['stage'] = _step['id']
            FIELDS[_f['key']] = _f
DEFAULTS = {k: f['default'] for k, f in FIELDS.items()}

PRESETS = {
    'standar': {'label': 'Normal', 'help': 'Nilai awal rencana.', 'values': {}},
    'sensitif': {'label': 'Cepat', 'help': 'Alarm lebih cepat, alarm palsu lebih mungkin.', 'values': {
        'det.ppe_conf': 0.40, 'temporal.helmet.window_n': 3, 'temporal.helmet.valid_n': 3,
        'temporal.helmet.window_d': 5, 'temporal.helmet.valid_d': 4, 'temporal.helmet.ratio': 0.7,
        'temporal.vest.window_n': 2, 'temporal.vest.valid_n': 2, 'temporal.vest.window_d': 5,
        'temporal.vest.valid_d': 4, 'temporal.vest.ratio': 0.7}},
    'tahan_palsu': {'label': 'Tahan alarm palsu', 'help': 'Butuh bukti lebih lama, alarm lebih lambat.', 'values': {
        'det.ppe_conf': 0.50, 'temporal.helmet.window_n': 6, 'temporal.helmet.valid_n': 5,
        'temporal.helmet.window_d': 10, 'temporal.helmet.valid_d': 8, 'temporal.helmet.ratio': 0.85,
        'temporal.helmet.recover_n': 3, 'temporal.vest.window_n': 5, 'temporal.vest.valid_n': 4,
        'temporal.vest.window_d': 9, 'temporal.vest.valid_d': 7, 'temporal.vest.ratio': 0.85,
        'temporal.vest.recover_n': 3}},
}
PRESET_KEYS = sorted({k for p in PRESETS.values() for k in p['values']} | {
    'det.ppe_conf', *[k for k in FIELDS if k.startswith('temporal.helmet.') or k.startswith('temporal.vest.')]})


class Invalid(ValueError):
    pass


def shown(f, v):
    """A value as the page shows it (percent fields as %, decimals with a comma)."""
    if f['pct']:
        return f'{round(v * 100)} %'
    text = f'{v:g}'.replace('.', ',')
    return f'{text} {f["unit"]}'.strip()


def coerce(key, value):
    """One value from the browser -> stored value; None = remove the override. Raises Invalid."""
    f = FIELDS.get(key)
    if f is None:
        raise Invalid(f'{key}: setelan tidak dikenal')
    if value is None or value == '':
        return None
    t = f['type']
    try:
        if t == 'bool':
            if not isinstance(value, bool):
                raise TypeError
            return value
        if t == 'enum':
            if str(value) not in [o[0] for o in f['options']]:
                raise TypeError
            return str(value)
        v = int(value) if t == 'int' and float(value) == int(float(value)) else float(value)
        if t == 'int' and not isinstance(v, int):
            raise TypeError
    except (TypeError, ValueError):
        raise Invalid(f'{f["label"]}: nilai tidak valid')
    if (f['min'] is not None and v < f['min']) or (f['max'] is not None and v > f['max']):
        raise Invalid(f'{f["label"]}: harus antara {shown(f, f["min"])} dan {shown(f, f["max"])}')
    return round(v, 4) if t == 'float' else v


def cross_check(eff):
    """Rules between settings of one effective set. Returns a list of messages (empty = fine)."""
    out = []
    if eff['det.ppe_weak'] > eff['det.ppe_conf']:
        out.append('Batas "ragu" harus lebih kecil dari batas PAKAI.')
    if eff['det.body_from'] >= eff['det.body_to']:
        out.append('Area rompi: "dari" harus lebih kecil dari "sampai".')
    if eff['temporal.fps_critical'] >= eff['temporal.fps_normal']:
        out.append('Batas "terlalu lambat" harus di bawah batas kamera normal.')
    for kind, name in (('helmet', 'Helm'), ('vest', 'Rompi')):
        k = f'temporal.{kind}.'
        if eff[k + 'valid_n'] > eff[k + 'window_n']:
            out.append(f'{name}: detik terisi minimal (normal) tidak boleh lebih dari jendelanya.')
        if eff[k + 'valid_d'] > eff[k + 'window_d']:
            out.append(f'{name}: detik terisi minimal (lambat) tidak boleh lebih dari jendelanya.')
        if eff[k + 'window_d'] < eff[k + 'window_n']:
            out.append(f'{name}: jendela kamera lambat tidak boleh lebih pendek dari jendela normal.')
        if eff[k + 'ratio'] + eff[k + 'recover_ratio'] < 1.05:
            out.append(f'{name}: batas melanggar + batas aman lagi minimal 105 % supaya status tidak '
                       f'bolak-balik di sekitar batas.')
    if eff['track.lost_s_low'] < eff['track.lost_s']:
        out.append('Nomor orang: waktu "pergi" saat kamera lambat tidak boleh lebih pendek dari saat normal.')
    return out


def nested(flat):
    out = {}
    for key, value in flat.items():
        node = out
        parts = key.split('.')
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    return out


class Pipeline:
    def __init__(self, store, path):
        self.store, self.path = store, Path(path)

    def data(self):
        d = self.store.kv_get('pipeline', None) or {}
        return {'global': d.get('global', {}), 'cameras': d.get('cameras', {}), 'ver': d.get('ver', 0),
                'updated': d.get('updated'), 'by': d.get('by')}

    def effective(self, camera=None, data=None):
        d = data or self.data()
        eff = dict(DEFAULTS)
        eff.update({k: v for k, v in d['global'].items() if k in FIELDS})
        if camera:
            eff.update({k: v for k, v in d['cameras'].get(camera, {}).items() if k in FIELDS})
        return eff

    def change(self, scope, set_=None, unset=(), user=None, cameras=()):
        """Apply a patch to one scope ('global' or a camera id). Returns (new data, changed keys). Raises Invalid."""
        d = copy.deepcopy(self.data())
        if scope == 'global':
            target = d['global']
        else:
            if not isinstance(scope, str) or not scope or len(scope) > 24:
                raise Invalid('kamera tidak valid')
            target = d['cameras'].setdefault(scope, {})
        changed = []
        for key, value in (set_ or {}).items():
            if scope != 'global' and FIELDS.get(key, {}).get('scope') == 'global':
                raise Invalid(f'{FIELDS[key]["label"]}: hanya bisa diatur global')
            v = coerce(key, value)
            if v is None:
                if key in target:
                    del target[key]
                    changed.append(key)
            elif target.get(key) != v:
                target[key] = v
                changed.append(key)
        for key in unset or ():
            if key in target:
                del target[key]
                changed.append(key)
        if scope != 'global' and not target:
            d['cameras'].pop(scope, None)
        problems = cross_check(self.effective(None, d))
        for cam in sorted(set(d['cameras']) | set(cameras)):  # a camera repeats the global problems: say them once
            problems += [f'{cam}: {msg}' for msg in cross_check(self.effective(cam, d)) if msg not in problems]
        if problems:
            raise Invalid(' '.join(dict.fromkeys(problems)))
        if changed:
            old = self.data()
            hist = self.store.kv_get('pipeline.history', [])
            hist.insert(0, {'t': time.time(), 'user': user, 'scope': scope, 'keys': changed, 'data': old})
            self.store.kv_set('pipeline.history', hist[:15])
            d.update(ver=d['ver'] + 1, updated=time.time(), by=user)
            self.store.kv_set('pipeline', d)
        self.write(cameras)
        return d, changed

    def restore(self, index, user=None, cameras=()):
        hist = self.store.kv_get('pipeline.history', [])
        if not 0 <= index < len(hist):
            raise Invalid('riwayat tidak ada')
        current = self.data()
        old = hist[index]['data']
        hist.insert(0, {'t': time.time(), 'user': user, 'scope': 'kembalikan', 'keys': ['*'], 'data': current})
        self.store.kv_set('pipeline.history', hist[:15])
        old = {**old, 'ver': current['ver'] + 1, 'updated': time.time(), 'by': user}
        self.store.kv_set('pipeline', old)
        self.write(cameras)
        return old

    def history(self):
        return [{k: h[k] for k in ('t', 'user', 'scope', 'keys')} for h in self.store.kv_get('pipeline.history', [])]

    def write(self, cameras=()):
        """Effective settings for the decision engine (atomic write)."""
        d = self.data()
        cams = sorted(set(d['cameras']) | set(cameras))
        doc = {'version': d['ver'], 'updated': d['updated'], 'global': nested(self.effective(None, d)),
               'cameras': {c: nested(self.effective(c, d)) for c in cams}}
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(doc, indent=1))
        os.replace(tmp, self.path)


def schema():
    presets = {k: {'label': v['label'], 'help': v['help'],
                   'values': {**{key: DEFAULTS[key] for key in PRESET_KEYS}, **v['values']}}
               for k, v in PRESETS.items()}
    return {'steps': STEPS, 'applies': APPLIES, 'presets': presets, 'sensors': list(SENSORS)}
