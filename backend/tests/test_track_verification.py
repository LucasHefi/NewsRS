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
    artifact = SimpleNamespace(id=artifact_id, size_bytes=len(original_bytes),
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
