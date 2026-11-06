"""The real-feed GPU browser probe must be explicitly enabled and package-pinned."""
import importlib.util
from pathlib import Path
import sys
import sqlite3
from uuid import uuid4

import pytest


@pytest.fixture
def probe(monkeypatch):
    directory = Path(__file__).resolve().parents[2] / 'tools/probes'
    monkeypatch.syspath_prepend(str(directory))
    spec = importlib.util.spec_from_file_location('flatpak_real_pipeline_probe', directory / 'flatpak_real_pipeline.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def arguments(path):
    return ['probe', '--bundle', str(path), '--bundle-sha256', '0' * 64,
            '--deb', str(path), '--deb-sha256', '0' * 64, '--chromium', str(path),
            '--ollama-install', str(path), '--ollama-models', str(path), '--text-model', 'test']


@pytest.mark.parametrize('extra', [[], ['--test-running-flatpak-hls'], ['--test-direct-isolated-obs'], ['--test-local-rtmp'], ['--test-newsrs-control'], ['--test-browser-control'], ['--test-backup-restore']])
def test_explicit_opt_in_precedes_file_or_process_access(probe, monkeypatch, tmp_path, extra):
    monkeypatch.setattr(sys, 'argv', arguments(tmp_path / 'missing') + extra)
    monkeypatch.setattr(probe, 'checked', lambda *_: pytest.fail('Unexpected package access'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected process'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2 and list(tmp_path.iterdir()) == []


def test_direct_obs_requires_running_bridge_before_file_access(probe, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'argv', arguments(tmp_path / 'missing') + ['--run-public-rss-gpu', '--test-direct-isolated-obs'])
    monkeypatch.setattr(probe, 'checked', lambda *_: pytest.fail('Unexpected package access'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2 and list(tmp_path.iterdir()) == []


def test_local_rtmp_requires_direct_isolated_obs_before_file_access(probe, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'argv', arguments(tmp_path / 'missing') + ['--run-public-rss-gpu', '--test-local-rtmp'])
    monkeypatch.setattr(probe, 'checked', lambda *_: pytest.fail('Unexpected package access'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2 and list(tmp_path.iterdir()) == []


def test_newsrs_control_requires_local_rtmp_before_file_access(probe, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'argv', arguments(tmp_path / 'missing') + ['--run-public-rss-gpu', '--test-newsrs-control'])
    monkeypatch.setattr(probe, 'checked', lambda *_: pytest.fail('Unexpected package access'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2 and list(tmp_path.iterdir()) == []


def test_browser_control_requires_newsrs_control_before_file_access(probe, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'argv', arguments(tmp_path / 'missing') + ['--run-public-rss-gpu', '--test-browser-control'])
    monkeypatch.setattr(probe, 'checked', lambda *_: pytest.fail('Unexpected package access'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2 and list(tmp_path.iterdir()) == []


def test_bad_package_hash_stops_before_process_launch(probe, monkeypatch, tmp_path):
    package = tmp_path / 'package'; package.write_bytes(b'not-the-pinned-package')
    monkeypatch.setattr(sys, 'argv', arguments(package) + ['--run-public-rss-gpu'])
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected process'))
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected process'))
    with pytest.raises(RuntimeError, match='hash mismatch'): probe.main()
    assert sorted(p.name for p in tmp_path.iterdir()) == ['package']


def test_only_owned_canonical_artifact_can_be_handed_to_obs(probe, tmp_path):
    job_id, entry_id = str(uuid4()), str(uuid4())
    directory = tmp_path / 'music-artifacts'; directory.mkdir()
    artifact = directory / (job_id + '.wav'); artifact.write_bytes(b'test audio')
    path, job, entry, digest = probe.pipeline_artifact(tmp_path, {'job_id': job_id, 'playlist_entry_id': entry_id})
    assert (path, job, entry) == (artifact, job_id, entry_id)
    assert digest == __import__('hashlib').sha256(b'test audio').hexdigest()
    with pytest.raises(RuntimeError, match='identity'):
        probe.pipeline_artifact(tmp_path, {'job_id': '../outside', 'playlist_entry_id': entry_id})
    artifact.unlink(); artifact.symlink_to(tmp_path / 'outside')
    with pytest.raises(RuntimeError, match='artifact'):
        probe.pipeline_artifact(tmp_path, {'job_id': job_id, 'playlist_entry_id': entry_id})


def test_obs_handoff_uses_private_temporary_snapshot(probe, monkeypatch, tmp_path):
    import rss_music_pipeline
    source = tmp_path / 'data'; source.mkdir()
    with sqlite3.connect(source / 'newsrs.sqlite3') as connection:
        connection.execute('CREATE TABLE evidence(value TEXT)')
        connection.execute("INSERT INTO evidence VALUES ('original')")
    audio = source / 'music.wav'; audio.write_bytes(b'audio')
    original = rss_music_pipeline.test_isolated_obs
    def verify(root, artifact, job, entry, digest):
        assert root.name.startswith('newsrs-rss-music-') and root != source
        assert artifact.read_bytes() == b'audio'
        with sqlite3.connect(root / 'newsrs.sqlite3') as connection:
            assert connection.execute('SELECT value FROM evidence').fetchone() == ('original',)
            connection.execute("UPDATE evidence SET value='copy'")
        return {'ok': True}
    monkeypatch.setattr(rss_music_pipeline, 'test_isolated_obs', verify)
    assert original(source, audio, 'job', 'entry', 'digest') == {'ok': True}
    with sqlite3.connect(source / 'newsrs.sqlite3') as connection:
        assert connection.execute('SELECT value FROM evidence').fetchone() == ('original',)
