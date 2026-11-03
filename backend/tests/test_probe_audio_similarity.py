"""Exercise the probe's delay-tolerant audio check without opening devices."""
from array import array
import importlib.util
import math
from pathlib import Path
import random
import sys


probe = Path(__file__).resolve().parents[2] / 'tools/probes/audio_similarity.py'
spec = importlib.util.spec_from_file_location('probe_audio_similarity', probe)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def pcm(seed):
    rng = random.Random(seed)
    amplitudes = [rng.randint(500, 9000) for _ in range(100)]
    samples = array('h', (round(amplitudes[i // 800] * math.sin(2 * math.pi * 440 * i / 8000))
                          for i in range(80000)))
    if sys.byteorder != 'little':
        samples.byteswap()
    return samples.tobytes()


def test_shifted_scaled_recording_matches_and_unrelated_audio_does_not():
    original = pcm(1)
    scaled = array('h')
    scaled.frombytes(original)
    if sys.byteorder != 'little':
        scaled.byteswap()
    scaled = array('h', (sample // 2 for sample in scaled))
    if sys.byteorder != 'little':
        scaled.byteswap()
    recording = b'\0' * (1600 * 2) + scaled.tobytes() + b'\0' * (800 * 2)
    result = module.similarity(original, recording)
    assert result['matched'] and result['correlation'] > .99
    assert result['capture_offset_seconds'] == .2
    assert not module.similarity(original, pcm(2))['matched']


def test_silence_and_incomplete_pcm_do_not_prove_a_match():
    assert not module.similarity(b'\0' * 160000, b'\0' * 160000)['matched']
    import pytest
    with pytest.raises(ValueError):
        module.similarity(b'\0', b'\0' * 160000)
