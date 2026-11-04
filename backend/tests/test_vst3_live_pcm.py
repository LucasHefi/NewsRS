"""PCM adapter must preserve channel order and never emit partial chunks."""
import struct
import time

import pytest

from newsrs import vst3_live_pcm as live
from newsrs.vst3_process import Vst3Error


class FakeEffect:
    latency_frames = 513

    def __init__(self, *_args, **kwargs):
        assert kwargs['realtime'] is True
        self.blocks = []
        self.closed = []
        self.fail_at = None
        self.scale = 1
        self.block_timeout = kwargs['block_timeout']
        self.delay = 0

    def process_block(self, data, *, timeout=None):
        self.blocks.append(data)
        if self.delay: time.sleep(self.delay)
        if self.fail_at == len(self.blocks):
            raise Vst3Error('simulated failure')
        samples = struct.unpack('<' + 'f' * (len(data) // 4), data)
        return struct.pack('<' + 'f' * len(samples), *(sample * self.scale for sample in samples))

    def close(self, *, graceful=True): self.closed.append(graceful)
    def abort(self): self.closed.append(False)


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setattr(live, 'IsolatedVst3Process', FakeEffect)
    return live.Vst3LivePCM('host', 'effect', 'class')


def test_stereo_frame_order_and_512_frame_boundaries(adapter):
    samples = [sample for n in range(1200) for sample in (n - 600, 600 - n)]
    pcm = struct.pack('<' + 'h' * len(samples), *samples)
    assert adapter.process(pcm) == pcm
    assert [len(block) // 8 for block in adapter.effect.blocks] == [512, 512, 176]
    assert adapter.latency_frames == 513 and adapter.clipped_samples == 0
    adapter.close()
    assert adapter.effect.closed == [True]


def test_conversion_saturates_and_reports_clipped_samples(adapter):
    adapter.effect.scale = 2
    pcm = struct.pack('<hhhhhh', 32767, -32768, 1000, -1000, 16383, -16384)
    result = struct.unpack('<hhhhhh', adapter.process(pcm))
    assert result == (32767, -32768, 2000, -2000, 32766, -32768)
    assert adapter.clipped_samples == 2


def test_failed_effect_discards_whole_chunk_and_cannot_continue(adapter):
    adapter.effect.fail_at = 2
    with pytest.raises(Vst3Error, match='simulated failure'):
        adapter.process(bytes(513 * 4))
    assert adapter.failed and adapter.clipped_samples == 0
    assert adapter.effect.closed == [False]
    with pytest.raises(Vst3Error, match='není aktivní'):
        adapter.process(bytes(4))


def test_chunk_deadline_discards_late_output(adapter):
    adapter.chunk_timeout = .02
    adapter.effect.delay = .04
    with pytest.raises(Vst3Error, match='časový limit'):
        adapter.process(bytes(4))
    assert adapter.failed and adapter.effect.closed == [False]


@pytest.mark.parametrize('broken', [b'\x00', struct.pack('<ff', float('nan'), 0.0)])
def test_invalid_effect_output_ends_session_without_pcm(adapter, monkeypatch, broken):
    monkeypatch.setattr(adapter.effect, 'process_block', lambda *_a, **_kw: broken)
    with pytest.raises(Vst3Error):
        adapter.process(bytes(4))
    assert adapter.failed and adapter.effect.closed == [False] and adapter.clipped_samples == 0


@pytest.mark.parametrize('invalid', [0, -1, 1.1, float('inf'), float('nan')])
def test_invalid_chunk_timeout_is_rejected_before_effect_starts(monkeypatch, invalid):
    monkeypatch.setattr(live, 'IsolatedVst3Process', lambda *_a, **_kw: pytest.fail('Effect started'))
    with pytest.raises(Vst3Error, match='časový limit'):
        live.Vst3LivePCM('host', 'effect', 'class', chunk_timeout=invalid)


@pytest.mark.parametrize('pcm', [b'', b'1', bytes((live.MAX_FRAMES + 1) * 4), bytearray(4)])
def test_invalid_chunk_is_rejected_without_advancing_effect(adapter, pcm):
    with pytest.raises(Vst3Error, match='Neplatný stereo blok'):
        adapter.process(pcm)
    assert adapter.effect.blocks == [] and not adapter.failed
