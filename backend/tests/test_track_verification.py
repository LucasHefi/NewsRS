from hashlib import sha256
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from newsrs import tracks


def test_growing_audio_is_rejected_without_reading_unbounded_data(tmp_path, monkeypatch):
    folder = tmp_path / 'music-artifacts'
    folder.mkdir(mode=0o700)
    artifact_id = str(uuid4())
    audio = folder / f'{artifact_id}.wav'
    original_bytes = b'synthetic track'
    audio.write_bytes(original_bytes)
    artifact = SimpleNamespace(id=artifact_id, audio_format="wav", size_bytes=len(original_bytes),
                               sha256=sha256(original_bytes).hexdigest())
    monkeypatch.setattr(tracks, 'default_database_path', lambda: tmp_path / 'newsrs.sqlite3')
    inode = audio.stat().st_ino
    read = os.read
    reads = 0

    def growing_read(fd, count):
        nonlocal reads
        if os.fstat(fd).st_ino == inode:
            reads += 1
            if reads > 2:
                pytest.fail('Verification continued reading a growing file.')
            with audio.open('ab') as output:
                output.write(b'x')
        return read(fd, count)

    monkeypatch.setattr(os, 'read', growing_read)
    with pytest.raises(HTTPException) as error:
        tracks._open_artifact(artifact)
    assert error.value.status_code == 409
    assert reads == 2


def test_download_snapshot_is_stable_after_source_changes(tmp_path, monkeypatch):
    folder = tmp_path / 'music-artifacts'; folder.mkdir(mode=0o700)
    artifact_id = str(uuid4()); audio = folder / f'{artifact_id}.wav'
    raw = b'synthetic track'; audio.write_bytes(raw)
    artifact = SimpleNamespace(id=artifact_id, audio_format="wav", size_bytes=len(raw), sha256=sha256(raw).hexdigest())
    monkeypatch.setattr(tracks, 'default_database_path', lambda: tmp_path / 'newsrs.sqlite3')
    snapshot = tracks._snapshot_artifact(artifact)
    try:
        audio.write_bytes(b'x' * len(raw))
        os.lseek(snapshot, 0, os.SEEK_SET)
        assert os.read(snapshot, len(raw)) == raw
    finally:
        os.close(snapshot)


def test_download_snapshot_rechecks_bytes_after_open(tmp_path, monkeypatch):
    audio = tmp_path / 'changed.wav'; audio.write_bytes(b'changed')
    artifact = SimpleNamespace(id=str(uuid4()), size_bytes=7, sha256=sha256(b'initial').hexdigest())
    monkeypatch.setattr(tracks, '_open_artifact', lambda _: os.open(audio, os.O_RDONLY))
    with pytest.raises(HTTPException) as error:
        tracks._snapshot_artifact(artifact)
    assert error.value.status_code == 409


def test_download_slot_and_file_are_released_on_disconnect(tmp_path):
    import asyncio
    audio = tmp_path / 'snapshot.wav'; audio.write_bytes(b'data')
    fd = os.open(audio, os.O_RDONLY)
    assert tracks._download_slots.acquire(blocking=False)
    response = tracks.DownloadResponse(fd, 0, 4, status_code=200, headers={'Content-Length': '4'})
    async def send(_message): raise OSError('client disconnected')
    async def receive(): return {'type': 'http.request'}
    with pytest.raises(Exception):
        asyncio.run(response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send))
    with pytest.raises(OSError): os.fstat(fd)
    assert tracks._download_slots.acquire(blocking=False)
    assert tracks._download_slots.acquire(blocking=False)
    tracks._download_slots.release(); tracks._download_slots.release()
