import math
from pathlib import Path
import struct
import wave

import pytest

from newsrs import vst3_render
from newsrs.vst3_process import Vst3Error, _command


def wav(path, samples, channels=2):
    with wave.open(str(path), 'wb') as output:
        output.setnchannels(channels); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(struct.pack('<' + 'h' * len(samples), *samples))


class Passthrough:
    latency_frames = 0
    def __init__(self, *_args): pass
    def __enter__(self): return self
    def __exit__(self, *_args): pass
    def process_block(self, samples): return samples


def args(): return dict(host='test-host', plugin='test.vst3', class_id='0' * 32)


def test_render_preserves_pcm_and_creates_separate_output(tmp_path, monkeypatch):
    monkeypatch.setattr(vst3_render, 'IsolatedVst3Process', Passthrough)
    source, target = tmp_path / 'source.wav', tmp_path / 'result.wav'
    values = [-32768, 32767, 100, -101] * 300
    wav(source, values); original = source.read_bytes()
    result = vst3_render.render_wav(source, target, **args())
    with wave.open(str(target), 'rb') as file:
        assert file.readframes(file.getnframes()) == struct.pack('<' + 'h' * len(values), *values)
    assert result['frames'] == 600 and result['clipped_samples'] == 0
    assert source.read_bytes() == original
    assert sorted(p.name for p in tmp_path.iterdir()) == ['result.wav', 'source.wav']


@pytest.mark.parametrize('delay,length', [(1, 1), (511, 100), (512, 1201), (513, 1201), (2048, 1201)])
def test_render_compensates_reported_delay_without_losing_end(tmp_path, monkeypatch, delay, length):
    class Delayed(Passthrough):
        latency_frames = delay

        def __init__(self, *_args):
            self.pending = [(0.0, 0.0)] * delay

        def process_block(self, samples):
            frames = list(struct.iter_unpack('<ff', samples))
            all_frames = self.pending + frames
            self.pending = all_frames[len(frames):]
            return b''.join(struct.pack('<ff', *frame) for frame in all_frames[:len(frames)])

    monkeypatch.setattr(vst3_render, 'IsolatedVst3Process', Delayed)
    source, target = tmp_path / 'source.wav', tmp_path / 'result.wav'
    values = [value for i in range(length) for value in (i % 10000 - 5000, 5000 - i % 10000)]
    wav(source, values)
    result = vst3_render.render_wav(source, target, **args())
    with wave.open(str(target), 'rb') as file:
        assert file.getnframes() == length
        assert file.readframes(length) == struct.pack('<' + 'h' * len(values), *values)
    assert result['latency_compensated'] is True and result['latency_samples'] == delay
    assert result['tail_included'] is False


def test_selected_tail_preserves_echo_after_last_input_with_latency(tmp_path, monkeypatch):
    from collections import deque

    class Echo(Passthrough):
        latency_frames = 513

        def __init__(self, *_args):
            self.echo = deque([(0.0, 0.0)] * 1000)
            self.delay = deque([(0.0, 0.0)] * self.latency_frames)

        def process_block(self, samples):
            result = []
            for left, right in struct.iter_unpack('<ff', samples):
                echo_left, echo_right = self.echo.popleft()
                self.echo.append((left, right))
                self.delay.append((left + echo_left * .5, right + echo_right * .5))
                result.extend(self.delay.popleft())
            return struct.pack('<' + 'f' * len(result), *result)

    monkeypatch.setattr(vst3_render, 'IsolatedVst3Process', Echo)
    source, target = tmp_path / 'source.wav', tmp_path / 'result.wav'
    wav(source, [0, 0] * 199 + [16000, -16000])
    result = vst3_render.render_wav(source, target, tail_seconds=1, **args())
    with wave.open(str(target), 'rb') as file:
        assert file.getnframes() == 48200
        output = list(struct.iter_unpack('<hh', file.readframes(file.getnframes())))
    assert output[199] == (16000, -16000)
    assert output[1199] == (8000, -8000)
    assert result['frames'] == 48200 and result['latency_samples'] == 513
    assert result['tail_included'] and result['tail_seconds'] == 1


@pytest.mark.parametrize('tail', [-1, 11, 0.5, True])
def test_invalid_tail_is_rejected_before_render(tmp_path, tail):
    with pytest.raises(vst3_render.RenderError, match='Dozvuk'):
        vst3_render.render_wav(tmp_path / 'in.wav', tmp_path / 'out.wav', tail_seconds=tail, **args())


def test_tail_must_fit_total_duration_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(vst3_render, 'IsolatedVst3Process', Passthrough)
    monkeypatch.setattr(vst3_render, '_MAX_FRAMES', 48000)
    source, target = tmp_path / 'source.wav', tmp_path / 'result.wav'
    wav(source, [100, -100])
    with pytest.raises(vst3_render.RenderError, match='Délka'):
        vst3_render.render_wav(source, target, tail_seconds=1, **args())
    assert not target.exists() and not list(tmp_path.glob('.newsrs-vst3-*'))


def test_failed_effect_does_not_publish_or_leave_partial(tmp_path, monkeypatch):
    class Broken(Passthrough):
        def process_block(self, _samples): raise Vst3Error('synthetic failure')
    monkeypatch.setattr(vst3_render, 'IsolatedVst3Process', Broken)
    source, target = tmp_path / 'source.wav', tmp_path / 'result.wav'
    wav(source, [100, -100] * 600)
    with pytest.raises(vst3_render.RenderError):
        vst3_render.render_wav(source, target, **args())
    assert sorted(p.name for p in tmp_path.iterdir()) == ['source.wav']


def test_concurrent_output_is_never_overwritten(tmp_path, monkeypatch):
    source, target = tmp_path / 'source.wav', tmp_path / 'result.wav'
    wav(source, [100, -100] * 100)
    class Race(Passthrough):
        def process_block(self, samples):
            target.write_bytes(b'existing'); return samples
    monkeypatch.setattr(vst3_render, 'IsolatedVst3Process', Race)
    with pytest.raises(vst3_render.RenderError):
        vst3_render.render_wav(source, target, **args())
    assert target.read_bytes() == b'existing'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['result.wav', 'source.wav']


def test_source_change_during_render_refuses_publication(tmp_path, monkeypatch):
    source, target = tmp_path / 'source.wav', tmp_path / 'result.wav'
    wav(source, [100, -100] * 100)
    class Mutating(Passthrough):
        def process_block(self, samples):
            with source.open('ab') as file: file.write(b'x')
            return samples
    monkeypatch.setattr(vst3_render, 'IsolatedVst3Process', Mutating)
    with pytest.raises(vst3_render.RenderError, match='změnil'):
        vst3_render.render_wav(source, target, **args())
    assert not target.exists() and not list(tmp_path.glob('.newsrs-vst3-*'))


def test_clipping_is_counted_and_limited(tmp_path, monkeypatch):
    class Loud(Passthrough):
        def process_block(self, samples):
            return struct.pack('<' + 'f' * (len(samples) // 4), *([1.5, -1.5] * (len(samples) // 8)))
    monkeypatch.setattr(vst3_render, 'IsolatedVst3Process', Loud)
    source, target = tmp_path / 'source.wav', tmp_path / 'result.wav'
    wav(source, [0, 0] * 20)
    result = vst3_render.render_wav(source, target, **args())
    with wave.open(str(target), 'rb') as file:
        values=struct.unpack('<40h',file.readframes(20))
    assert result['clipped_samples'] == 40 and set(values) == {-32768, 32767}


def test_unsupported_wav_and_existing_destination_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(vst3_render, 'IsolatedVst3Process', Passthrough)
    source, target = tmp_path / 'source.wav', tmp_path / 'result.wav'
    wav(source, [100] * 50, channels=1)
    with pytest.raises(vst3_render.RenderError, match='stereo'):
        vst3_render.render_wav(source, target, **args())
    assert not target.exists() and not list(tmp_path.glob('.newsrs-vst3-*'))
    target.write_bytes(b'existing')
    with pytest.raises(vst3_render.RenderError, match='existuje'):
        vst3_render.render_wav(source, target, **args())
    assert target.read_bytes() == b'existing'


@pytest.mark.parametrize('class_id', ['', '-invalid', 'a' * 31, 'g' * 32, None])
def test_bad_vst3_class_id_is_rejected_before_spawning(class_id):
    with pytest.raises(Vst3Error):
        _command(Path('/tmp/host'), Path('/tmp/a.vst3'), class_id, test_port=12345)
