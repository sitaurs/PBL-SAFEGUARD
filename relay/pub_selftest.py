#!/usr/bin/env python3
"""Feed JPEG files into the publisher's ffmpeg command and report what it wrote.

  python3 pub_selftest.py OUT.flv JPEG_DIR [seconds] [fps]
"""
import asyncio
import glob
import subprocess
import sys
import time

from publisher import Publisher


async def main():
    out, folder = sys.argv[1], sys.argv[2]
    seconds = float(sys.argv[3]) if len(sys.argv) > 3 else 10
    fps = float(sys.argv[4]) if len(sys.argv) > 4 else 15
    frames = [open(p, 'rb').read() for p in sorted(glob.glob(folder + '/*.jpg'))]
    pub = Publisher('selftest', out)
    await asyncio.sleep(1)
    start, seq = time.monotonic(), 0
    while time.monotonic() - start < seconds:
        pub.push(frames[seq % len(frames)], seq)
        seq += 1
        await asyncio.sleep(1 / fps)
    print('report', pub.report())
    await pub.close()
    probe = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v:0', '-show_entries',
                            'stream=codec_name,avg_frame_rate,nb_read_frames:format=duration', '-of', 'csv=p=0', out],
                           capture_output=True, text=True)
    print('ffprobe', probe.stdout.replace('\n', ' '), probe.stderr[:200])


asyncio.run(main())
