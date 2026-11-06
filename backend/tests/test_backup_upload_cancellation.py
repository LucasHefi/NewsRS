import asyncio
import sys
import threading

import pytest

from newsrs import backup_api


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
