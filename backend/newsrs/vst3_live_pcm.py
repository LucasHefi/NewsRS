"""Experimental PCM adapter for the separately isolated realtime VST3 child.

This is a building block, not a streaming or bypass implementation. A caller
must handle the declared effect latency, clipping reports, and stream failure.
"""
import math
import struct
import threading
import time

from newsrs.vst3_process import IsolatedVst3Process, Vst3Error

MAX_FRAMES = 4800  # At most 100 ms of 48 kHz audio per input call.
EFFECT_BLOCK = 512


class Vst3LivePCM:
    """Convert complete stereo s16le chunks through one realtime VST3 effect."""
    def __init__(self, host, plugin, class_id, *, parameters=None, block_timeout=.1, chunk_timeout=.25,
                 _effect_factory=None):
        if (not isinstance(chunk_timeout, (int, float)) or not math.isfinite(chunk_timeout)
                or not 0 < chunk_timeout <= 1):
            raise Vst3Error('Neplatný časový limit průběžného zvuku.')
        factory = _effect_factory if _effect_factory is not None else IsolatedVst3Process
        self.effect = factory(host, plugin, class_id, parameters=parameters,
                              realtime=True, block_timeout=block_timeout)
        self.chunk_timeout = chunk_timeout
        self.latency_frames = self.effect.latency_frames
        self.clipped_samples = 0
        self.failed = False
        self._closed = False
        self._lock = threading.RLock()

    def process(self, pcm: bytes) -> bytes:
        with self._lock:
            if self._closed or self.failed:
                raise Vst3Error('Průběžný efekt již není aktivní.')
            if not isinstance(pcm, bytes) or not pcm or len(pcm) % 4 or len(pcm) > MAX_FRAMES * 4:
                raise Vst3Error('Neplatný stereo blok průběžného zvuku.')
            result = bytearray()
            clipped = 0
            deadline = time.monotonic() + self.chunk_timeout
            try:
                for offset in range(0, len(pcm), EFFECT_BLOCK * 4):
                    block = pcm[offset:offset + EFFECT_BLOCK * 4]
                    samples = struct.unpack('<' + 'h' * (len(block) // 2), block)
                    floating = struct.pack('<' + 'f' * len(samples), *(sample / 32768 for sample in samples))
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise Vst3Error('Průběžný efekt překročil časový limit bloku.')
                    processed = self.effect.process_block(floating, timeout=min(self.effect.block_timeout, remaining))
                    if len(processed) != len(floating):
                        raise Vst3Error('Efekt vrátil neúplný zvukový blok.')
                    values = []
                    for (sample,) in struct.iter_unpack('<f', processed):
                        if not math.isfinite(sample):
                            raise Vst3Error('Efekt vrátil neplatné zvukové hodnoty.')
                        value = round(sample * 32768)
                        if value < -32768 or value > 32767:
                            clipped += 1
                            value = max(-32768, min(32767, value))
                        values.append(value)
                    result.extend(struct.pack('<' + 'h' * len(values), *values))
                    if time.monotonic() > deadline:
                        raise Vst3Error('Průběžný efekt překročil časový limit bloku.')
            except Exception:
                # A child may already have consumed part of this chunk; it
                # cannot safely be retried or resumed as if nothing happened.
                self.failed = True
                self.effect.abort()
                raise
            self.clipped_samples += clipped
            return bytes(result)

    def close(self, *, graceful=True):
        with self._lock:
            if not self._closed:
                self._closed = True
                self.effect.close(graceful=graceful and not self.failed)

    def __enter__(self): return self
    def __exit__(self, exc_type, _exc, _traceback): self.close(graceful=exc_type is None)
