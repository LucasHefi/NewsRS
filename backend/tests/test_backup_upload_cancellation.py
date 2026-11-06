import asyncio
import os
import sys
import threading
from uuid import uuid4

import pytest

from newsrs import backup_api


@pytest.mark.skipif(sys.platform == 'win32', reason='Exercises the Linux local archive descriptor path')
def test_local_restore_completes_after_repeated_request_cancellation(tmp_path, monkeypatch):
    from newsrs.backup_bundle import create_backup
    from test_job_queue import fixture_queue
    from test_playlist import make_track
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    artifact = make_track(tmp_path, queue, spec, 'cancel-local-restore')
    directory = tmp_path / 'backups'; directory.mkdir(mode=0o700)
    identifier = str(uuid4()); archive = directory / f'{identifier}.zip'
    create_backup(tmp_path, archive); original = archive.read_bytes()
    started, release = threading.Event(), threading.Event()
    real_restore = backup_api.restore_backup
    captured = {}

    def delayed_restore(source, destination, *, source_fd):
        captured.update(fd=source_fd, destination=destination)
        started.set()
        if not release.wait(10): raise RuntimeError('test worker was not released')
        os.fstat(source_fd)
        return real_restore(source, destination, source_fd=source_fd)

    monkeypatch.setattr(backup_api, 'restore_backup', delayed_restore)

    async def scenario():
        task = asyncio.create_task(backup_api.restore_local_backup(identifier))
        try:
            for _ in range(500):
                if started.is_set(): break
                await asyncio.sleep(.01)
            assert started.is_set()
            for _ in range(2):
                task.cancel(); await asyncio.sleep(.02)
                assert not task.done() and os.fstat(captured['fd']).st_size == len(original)
            release.set()
            with pytest.raises(asyncio.CancelledError): await task
            destination = captured['destination']
            assert (destination / 'music-artifacts' / f'{artifact}.wav').read_bytes() == (tmp_path / 'music-artifacts' / f'{artifact}.wav').read_bytes()
            assert archive.read_bytes() == original
            assert not (tmp_path / 'backup-incoming').exists()
            assert [item['id'] for item in client.get('/api/v1/backups').json()['restores']] == [destination.name]
        finally:
            release.set()
            if not task.done():
                try: await task
                except asyncio.CancelledError: pass

    try: asyncio.run(scenario())
    finally: client.close(); engine.dispose()


@pytest.mark.skipif(sys.platform == 'win32', reason='Exercises the Linux upload path')
def test_restore_upload_keeps_input_until_cancelled_worker_finishes(tmp_path, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    observed = []

    def directory(name):
        path = tmp_path / name
        path.mkdir(exist_ok=True)
        return path

    def restore(source, _target):
        started.set()
        if not release.wait(5):
            raise RuntimeError('test worker was not released')
        observed.append(source.read_bytes())
        return {}

    class Request:
        headers = {'content-type': 'application/zip'}

        async def stream(self):
            yield b'test archive'

    monkeypatch.setattr(backup_api, '_directory', directory)
    monkeypatch.setattr(backup_api, 'restore_backup', restore)

    async def scenario():
        task = asyncio.create_task(backup_api.restore_upload(Request()))
        try:
            for _ in range(200):
                if started.is_set():
                    break
                await asyncio.sleep(.01)
            assert started.is_set()
            incoming = directory('backup-incoming')
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(.02)
                assert not task.done()
                assert len(list(incoming.iterdir())) == 1
            release.set()
            try:
                await task
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError('Cancellation must still propagate')
            assert observed == [b'test archive']
            assert list(incoming.iterdir()) == []
        finally:
            release.set()
            if not task.done():
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform == 'win32', reason='Exercises the Linux upload path')
def test_cancelled_upload_waits_for_inflight_disk_write_before_cleanup(tmp_path, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    restored = []

    def directory(name):
        path = tmp_path / name
        path.mkdir(exist_ok=True)
        return path

    def blocked_sync(fd):
        started.set()
        if not release.wait(5):
            raise RuntimeError('test worker was not released')
        # The descriptor must remain open until the disk operation returns.
        backup_api.os.fstat(fd)
        finished.set()

    class Request:
        headers = {'content-type': 'application/zip'}

        async def stream(self):
            yield b'test archive'

    monkeypatch.setattr(backup_api, '_directory', directory)
    monkeypatch.setattr(backup_api.os, 'fsync', blocked_sync)
    monkeypatch.setattr(backup_api, 'restore_backup', lambda *args: restored.append(args))

    async def scenario():
        task = asyncio.create_task(backup_api.restore_upload(Request()))
        try:
            for _ in range(200):
                if started.is_set():
                    break
                await asyncio.sleep(.01)
            assert started.is_set()
            incoming = directory('backup-incoming')
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(.02)
                assert not task.done()
                assert len(list(incoming.iterdir())) == 1
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert finished.is_set()
            assert not restored
            assert list(incoming.iterdir()) == []
        finally:
            release.set()
            if not task.done():
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    asyncio.run(scenario())
