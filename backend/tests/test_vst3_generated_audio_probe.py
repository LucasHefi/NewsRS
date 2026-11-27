import importlib.util
from pathlib import Path
import sys
import wave

import pytest


@pytest.fixture
def probe():
    path = Path(__file__).resolve().parents[2] / 'tools/probes/vst3_generated_audio_smoke.py'
    spec = importlib.util.spec_from_file_location('vst3_generated_audio_probe', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def test_explicit_opt_in_before_access(probe, monkeypatch, tmp_path):
    args = ['probe']
    for name in ('audio', 'host', 'plugin'):
        args += ['--' + name, str(tmp_path / 'missing'), '--' + name + '-sha256', '0' * 64]
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe, 'checked_file', lambda *_: pytest.fail('Unexpected file access'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2 and not list(tmp_path.iterdir())


def test_audio_stats_checks_format_and_truncation(probe, tmp_path):
    path = tmp_path / 'synthetic.wav'
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        audio.writeframes(b'\x00\x01\x00\xff' * 480000)
    result = probe.audio_stats(path)
    assert result['frames'] == 480000 and result['duration_seconds'] == 10
    assert result['channel_rms'] == [256, 256] and result['full_scale_samples'] == [0, 0]
    with path.open('r+b') as file: file.truncate(path.stat().st_size - 4)
    with pytest.raises(ValueError, match='Incomplete WAV'): probe.audio_stats(path)


def test_outside_audio_is_rejected_before_its_contents_are_read(probe, monkeypatch, tmp_path):
    project = tmp_path / 'project'
    (project / 'data/spikes').mkdir(parents=True)
    monkeypatch.setattr(probe, 'ROOT', project)
    outside = tmp_path / 'outside.wav'; outside.write_bytes(b'not a test sample')
    args = ['probe', '--run-generated-vst3']
    for name in ('audio', 'host', 'plugin'):
        args += ['--' + name, str(outside), '--' + name + '-sha256', '0' * 64]
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe, 'checked_file', lambda *_: pytest.fail('Unexpected content read'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2
