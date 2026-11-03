"""Compare decoded mono PCM by its time-varying energy, allowing start delay.

This is a diagnostic for isolated audio probes, not a perceptual quality or
content-identification metric. Inputs are little-endian signed 16-bit at 8 kHz.
"""
from array import array
import math
import sys


def _envelope(pcm: bytes, window: int = 400) -> list[float]:
    if len(pcm) % 2:
        raise ValueError('Incomplete PCM sample')
    samples = array('h')
    samples.frombytes(pcm)
    if sys.byteorder != 'little':
        samples.byteswap()
    return [math.sqrt(sum(value * value for value in samples[i:i + window]) / window)
            for i in range(0, len(samples) - window + 1, window)]


def similarity(reference: bytes, captured: bytes) -> dict:
    """Find the strongest overlap of at least four seconds, in 50 ms windows."""
    a, b = _envelope(reference), _envelope(captured)
    minimum = 80
    best = None
    for offset in range(-len(a) + minimum, len(b) - minimum + 1):
        start_a, start_b = max(0, -offset), max(0, offset)
        count = min(len(a) - start_a, len(b) - start_b)
        x, y = a[start_a:start_a + count], b[start_b:start_b + count]
        mean_x, mean_y = sum(x) / count, sum(y) / count
        dx = [v - mean_x for v in x]
        dy = [v - mean_y for v in y]
        xx, yy = sum(v * v for v in dx), sum(v * v for v in dy)
        # Silence and nearly constant tones cannot establish identity this way.
        if mean_x < 20 or mean_y < 20 or xx / count < 25 or yy / count < 25:
            continue
        score = sum(u * v for u, v in zip(dx, dy)) / math.sqrt(xx * yy)
        if best is None or score > best['correlation']:
            best = {'correlation': score, 'overlap_seconds': count * .05,
                    'capture_offset_seconds': offset * .05}
    if best is None:
        return {'matched': False, 'correlation': None, 'overlap_seconds': 0}
    return {'matched': best['correlation'] >= .7, 'correlation': round(best['correlation'], 4),
            'overlap_seconds': round(best['overlap_seconds'], 2),
            'capture_offset_seconds': round(best['capture_offset_seconds'], 2)}
