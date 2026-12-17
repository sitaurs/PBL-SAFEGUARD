"""Bounded sliding window for live video; retain only the newest unsent frame.

The producer is local to the API and is acknowledged after validation. Phone
paint acknowledgements govern this separate window, so a network round trip
does not have to finish between every pair of frames.
"""
import asyncio
import time
from collections import OrderedDict


class LiveWindow:
    MAX_BYTES = 1024 * 1024
    ACK_TIMEOUT = 4.0

    def __init__(self, window=4):
        self.window = max(1, min(8, window))
        self.pending = None
        self.awaiting = OrderedDict()
        self.wake = asyncio.Event()

    def offer(self, seq, packet):
        if len(packet) > self.MAX_BYTES:
            raise ValueError("Live packet exceeds bounded window")
        self.pending = (seq, packet)
        self.wake.set()

    def acknowledge(self, seq):
        if type(seq) is not int or seq not in self.awaiting:
            return
        # A latest-frame renderer may intentionally skip earlier frames. Only
        # accept an ACK for a frame actually sent, then release preceding ones.
        while self.awaiting:
            current, _ = self.awaiting.popitem(last=False)
            if current == seq:
                break
        self.wake.set()

    async def run(self, send):
        while True:
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=0.5)
            except asyncio.TimeoutError:
                pass
            self.wake.clear()
            if self.awaiting and time.monotonic() - next(iter(self.awaiting.values()))[0] > self.ACK_TIMEOUT:
                raise asyncio.TimeoutError('Live display acknowledgement timed out')
            if self.pending is None or len(self.awaiting) >= self.window:
                continue
            seq, packet = self.pending
            if self.awaiting and sum(size for _, size in self.awaiting.values()) + len(packet) > self.MAX_BYTES:
                continue
            self.pending = None
            self.awaiting[seq] = (time.monotonic(), len(packet))
            await asyncio.wait_for(send(packet), timeout=self.ACK_TIMEOUT)
