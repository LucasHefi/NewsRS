"""The host worker uses only a live, validated desktop dataset handoff."""
import json
import os
import signal
import subprocess
import sys
from uuid import uuid4

import pytest

fcntl = pytest.importorskip('fcntl')

from newsrs.dataset_selection import MARKER
from newsrs.migrate import upgrade_database
from newsrs.running_dataset import RECORD, publish_running_dataset, running_dataset


@pytest.fixture
def datasets(tmp_path):
    base = tmp_path / 'data'
    base.mkdir(mode=0o700)
    upgrade_database(base / 'newsrs.sqlite3')
    restores = base / 'restores'
    restores.mkdir(mode=0o700)
    restored = restores / str(uuid4())
    restored.mkdir(mode=0o700)
    upgrade_database(restored / 'newsrs.sqlite3')
    return base, restored


def test_live_dataset_is_not_the_selection_for_the_next_start(datasets):
    base, restored = datasets
    (base / MARKER).write_text(json.dumps({'relative': '', 'revision': str(uuid4())}))
    (base / MARKER).chmod(0o600)
    with publish_running_dataset(base, restored) as published:
        assert published
        assert running_dataset(base) == restored
    assert (base / RECORD).exists()  # Crash or shutdown can leave this private record.
    assert running_dataset(base) is None


def test_handoff_rejects_unsafe_or_unlocked_record(datasets, tmp_path):
    base, restored = datasets
    with publish_running_dataset(base, restored) as published:
        assert published
        record = base / RECORD
        record.chmod(0o644)
        assert running_dataset(base) is None
        record.chmod(0o600)
        link = tmp_path / 'other-link'
        os.link(record, link)
        assert running_dataset(base) is None
        link.unlink()
        assert running_dataset(base) == restored
    (base / RECORD).unlink()
    (base / RECORD).symlink_to(restored / 'newsrs.sqlite3')
    assert running_dataset(base) is None


@pytest.mark.parametrize('body', [b'{', b'{"version":true,"relative":""}',
    b'{"version":1,"relative":"../outside"}', b'{"version":1,"relative":"/etc"}', b' ' * 4097])
def test_malformed_live_record_never_selects_a_dataset(datasets, body):
    base, _ = datasets
    fd = os.open(base / RECORD, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.write(fd, body)
        assert running_dataset(base) is None
    finally:
        os.close(fd)


def test_replacement_during_validation_never_returns_old_dataset(datasets, monkeypatch):
    from newsrs import running_dataset as module
    base, restored = datasets
    verify = module._verify_dataset
    with publish_running_dataset(base, restored):
        def replace_record(root, relative):
            result = verify(root, relative)
            replacement = root / 'replacement'
            replacement.write_text('{}')
            os.replace(replacement, root / RECORD)
            return result
        monkeypatch.setattr(module, '_verify_dataset', replace_record)
        assert running_dataset(base) is None


def test_stopped_publisher_during_validation_never_returns_old_dataset(datasets, monkeypatch):
    from newsrs import running_dataset as module
    base, restored = datasets
    publisher = publish_running_dataset(base, restored)
    assert publisher.__enter__()
    verify = module._verify_dataset
    def stop_publisher(root, relative):
        result = verify(root, relative)
        publisher.__exit__(None, None, None)
        return result
    monkeypatch.setattr(module, '_verify_dataset', stop_publisher)
    assert running_dataset(base) is None


def test_unavailable_publication_does_not_stop_desktop(tmp_path):
    absent = tmp_path / 'missing'
    with publish_running_dataset(absent, absent) as published:
        assert published is False
    assert not absent.exists()


def test_cleanup_error_does_not_leak_a_live_lock(datasets, monkeypatch):
    from newsrs import running_dataset as module
    base, restored = datasets
    unlink = module.os.unlink
    def fail_temporary_cleanup(path, *args, **kwargs):
        if str(path).startswith(str(base / '.newsrs-running-')):
            raise PermissionError('simulated cleanup failure')
        return unlink(path, *args, **kwargs)
    monkeypatch.setattr(module.os, 'unlink', fail_temporary_cleanup)
    with publish_running_dataset(base, restored) as published:
        assert published
        assert running_dataset(base) == restored
    assert running_dataset(base) is None


def test_killed_publisher_leaves_no_live_dataset(datasets):
    base, restored = datasets
    code = ('import sys,time\n'
            'from pathlib import Path\n'
            'from newsrs.running_dataset import publish_running_dataset\n'
            'with publish_running_dataset(Path(sys.argv[1]),Path(sys.argv[2])) as ok:\n'
            ' print("ready" if ok else "failed",flush=True)\n'
            ' time.sleep(60)\n')
    process = subprocess.Popen([sys.executable, '-c', code, str(base), str(restored)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == 'ready'
        assert running_dataset(base) == restored
        process.send_signal(signal.SIGKILL)
        process.wait(timeout=5)
        assert (base / RECORD).exists()
        assert running_dataset(base) is None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
