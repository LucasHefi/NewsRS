"""ACE-Step's queue path shares publication and cancellation invariants."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import wave

import pytest

from newsrs import acestep_worker, music_supervisor
from newsrs.job_queue import JobSpec
from newsrs.yue_worker import WorkerError
from test_job_queue import fixture_queue


def test_verify_pins_model_files_and_rejects_modification(tmp_path, monkeypatch):
    root = tmp_path / 'upstream'; root.mkdir()
    (root / '.git').mkdir()
    (root / '.venv/bin').mkdir(parents=True)
    interpreter = tmp_path / 'python/bin'; interpreter.mkdir(parents=True)
    (interpreter / 'python').write_bytes(b'python')
    (root / '.venv/bin/python').symlink_to(interpreter / 'python')
    (root / 'checkpoints/model').mkdir(parents=True)
    weight = root / 'checkpoints/model/weights'; weight.write_bytes(b'good')
    monkeypatch.setattr(acestep_worker, 'WEIGHTS', {'model/weights':hashlib.sha256(b'good').hexdigest()})
    class Result:
        stdout = acestep_worker.REVISION + '\n'
    monkeypatch.setattr(acestep_worker.subprocess, 'run', lambda *_a, **_kw: Result())
    with acestep_worker.verified_files(acestep_worker.AceRuntime(root)) as files:
        assert os.read(files.descriptors['model/weights'], 4) == b'good'
        weight.write_bytes(b'changed')
        with pytest.raises(WorkerError): acestep_worker.verify_unchanged(files)
    with pytest.raises(WorkerError):
        with acestep_worker.verified_files(acestep_worker.AceRuntime(root)): pass
    with pytest.raises(WorkerError):
        with acestep_worker.verified_files(acestep_worker.AceRuntime(root, model_id='unknown')): pass


def test_supervisor_claims_ace_and_publishes_validated_wav(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    ace = JobSpec(spec.lyric_revision_id, 'acestep', acestep_worker.MODEL_ID, 10, 42, style='fiktivní')
    yue = JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 10, 42)
    other, _ = queue.enqueue('other', yue); job, _ = queue.enqueue('ace', ace)
    @contextmanager
    def verified(_runtime): yield object()
    monkeypatch.setattr(acestep_worker, 'verified_files', verified)
    monkeypatch.setattr(acestep_worker, 'verify_unchanged', lambda _files: None)
    monkeypatch.setattr(music_supervisor, '_gpu_free_mib', lambda: 8000)
    class Done:
        class process:
            @staticmethod
            def poll(): return 0
        def wait(self, _timeout): return 0
    def start(_files, request, work):
        assert request.lyrics == 'Sloka' and request.style == 'fiktivní'
        with wave.open(str(work / 'song.wav'), 'wb') as wav:
            wav.setnchannels(2); wav.setsampwidth(2); wav.setframerate(48000); wav.writeframes(b'\x01\x00' * 32)
        return Done()
    monkeypatch.setattr(acestep_worker, 'start_verified', start)
    outcome = music_supervisor.run_one(queue, acestep_worker.AceRuntime(tmp_path/'unused'), tmp_path)
    assert outcome.status == 'succeeded' and outcome.job_id == job.id
    assert queue.get(other.id).status == 'queued'
    assert (tmp_path/'music-artifacts'/f'{job.id}.wav').is_file()
    engine.dispose()


def test_supervisor_stops_ace_before_acknowledging_cancel(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('ace-cancel', JobSpec(spec.lyric_revision_id,'acestep',acestep_worker.MODEL_ID,10,42))
    @contextmanager
    def verified(_runtime): yield object()
    monkeypatch.setattr(acestep_worker, 'verified_files', verified)
    monkeypatch.setattr(acestep_worker, 'verify_unchanged', lambda _files: None)
    monkeypatch.setattr(music_supervisor, '_gpu_free_mib', lambda: 8000)
    stopped = []
    class Running:
        class process:
            @staticmethod
            def poll(): return None
        def ace_phase(self): return None
        def stop(self): stopped.append(queue.get(job.id).status)
    def start(_files, _request, _work):
        queue.cancel(job.id)
        return Running()
    monkeypatch.setattr(acestep_worker, 'start_verified', start)
    outcome = music_supervisor.run_one(queue, acestep_worker.AceRuntime(tmp_path/'unused'), tmp_path)
    assert outcome.status == 'cancelled' and stopped == ['cancel_requested']
    assert not (tmp_path/'music-artifacts'/f'{job.id}.wav').exists()
    engine.dispose()


def test_ace_reports_monotonic_named_phases_without_percent(tmp_path, monkeypatch):
    from types import SimpleNamespace
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('ace-phases', JobSpec(spec.lyric_revision_id, 'acestep', acestep_worker.MODEL_ID, 10, 42))
    @contextmanager
    def verified(_runtime): yield object()
    monkeypatch.setattr(acestep_worker, 'verified_files', verified)
    monkeypatch.setattr(acestep_worker, 'verify_unchanged', lambda _files: None)
    monkeypatch.setattr(music_supervisor, '_gpu_free_mib', lambda: 8000)
    clock = iter(range(0, 1000, 4))
    monkeypatch.setattr(music_supervisor, 'time', SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _: None))
    class Running:
        class Process:
            polls = 0
            def poll(self):
                self.polls += 1
                return None if self.polls <= 5 else 0
        process = Process()
        phases = iter([51, 52, 51, 80, 99])
        def ace_phase(self): return next(self.phases)
        def wait(self, _timeout): return 0
        def stop(self): pass
    def start(_files, _request, work):
        with wave.open(str(work/'song.wav'), 'wb') as wav:
            wav.setnchannels(2); wav.setsampwidth(2); wav.setframerate(48000); wav.writeframes(b'\x01\x00' * 32)
        return Running()
    monkeypatch.setattr(acestep_worker, 'start_verified', start)
    observed = []
    heartbeat = queue.heartbeat
    def observe(*args, **kwargs):
        cancelled = heartbeat(*args, **kwargs)
        if kwargs.get('progress') is not None:
            row = next(item for item in client.get('/api/v1/music/jobs').json() if item['id'] == job.id)
            active = next(item for item in client.get('/api/v1/music/jobs/active').json()['active'] if item['id'] == job.id)
            observed.append((row['progress'], row['progress_stage']))
            assert (active['progress'],active['progress_stage']) == observed[-1]
        return cancelled
    monkeypatch.setattr(queue, 'heartbeat', observe)
    assert music_supervisor.run_one(queue, acestep_worker.AceRuntime(tmp_path/'unused'), tmp_path).status == 'succeeded'
    assert observed == [(None, 'ace_preparing'), (None, 'ace_generating'), (None, 'ace_generating'),
                        (None, 'ace_decoding'), (None, 'ace_finishing')]
    done = next(item for item in client.get('/api/v1/music/jobs').json() if item['id'] == job.id)
    assert done['progress'] == 1 and done['progress_stage'] is None
    client.close(); engine.dispose()


def test_unrecognized_or_terminal_ace_progress_is_never_presented_as_percent(tmp_path, monkeypatch):
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('ace-unknown-phase', JobSpec(spec.lyric_revision_id, 'acestep', acestep_worker.MODEL_ID, 10, 42))
    lease = queue.claim(engine='acestep', model=acestep_worker.MODEL_ID)
    queue.heartbeat(job.id, lease.token, progress=0.6)
    view = next(item for item in client.get('/api/v1/music/jobs').json() if item['id'] == job.id)
    assert view['progress'] is None and view['progress_stage'] is None
    queue.fail(job.id, lease.token, 'worker_error')
    view = next(item for item in client.get('/api/v1/music/jobs').json() if item['id'] == job.id)
    assert view['status'] == 'failed' and view['progress'] is None and view['progress_stage'] is None
    client.close(); engine.dispose()
