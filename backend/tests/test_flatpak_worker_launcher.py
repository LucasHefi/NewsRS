import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from uuid import uuid4

from newsrs.migrate import upgrade_database
from newsrs.music_watch_status import observe


def setup_process(tmp_path):
    root = tmp_path / 'data'
    root.mkdir(mode=0o700)
    upgrade_database(root / 'newsrs.sqlite3')
    commands = tmp_path / 'bin'
    commands.mkdir()
    zenity = commands / 'zenity'
    zenity.write_text('''#!/bin/sh
case "$1" in
 --info) : > "$TEST_DIR/ready"; while [ ! -e "$TEST_DIR/stop" ]; do /bin/sleep 0.05; done;;
 --error) printf "%s" "$*" > "$TEST_DIR/error";;
 --question) : > "$TEST_DIR/question"; [ "${TEST_CANCEL_QUESTION:-0}" != 1 ] || exit 1;;
 --file-selection) [ -n "${TEST_CHOSEN_DATA:-}" ] || exit 1; printf '%s\n' "$TEST_CHOSEN_DATA";;
esac
''')
    zenity.chmod(0o755)
    env = dict(os.environ, PATH=f'{commands}:/usr/bin:/bin', TEST_DIR=str(tmp_path),
               PYTHONPATH=os.environ.get('NEWSRS_TEST_BACKEND_ROOT', str(Path(__file__).resolve().parents[1])))
    command = [sys.executable, '-s', '-m', 'newsrs.flatpak_worker_launcher', '--data-dir', str(root)]
    return root, env, command


def wait_until(predicate, process, seconds=12):
    deadline = time.monotonic() + seconds
    while not predicate():
        if process.poll() is not None:
            raise AssertionError(process.communicate())
        if time.monotonic() >= deadline:
            raise AssertionError('Timed out waiting for process')
        time.sleep(0.05)


def test_launcher_starts_one_watcher_and_stops_it(tmp_path):
    root, env, command = setup_process(tmp_path)
    process = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_until(lambda: (tmp_path / 'ready').exists(), process)
        assert observe(root)['state'] == 'recent'
        duplicate = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
        assert duplicate.returncode == 1
        assert 'už běží' in (tmp_path / 'error').read_text()
        assert observe(root)['state'] == 'recent'
        (tmp_path / 'stop').touch()
        output = process.communicate(timeout=35)
        assert process.returncode == 0, output
        assert observe(root)['state'] == 'offline'
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)


def test_watcher_stops_if_launcher_is_killed(tmp_path):
    root, env, command = setup_process(tmp_path)
    process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_until(lambda: (tmp_path / 'ready').exists(), process)
        assert observe(root)['state'] == 'recent'
        os.kill(process.pid, signal.SIGKILL)
        process.wait(timeout=5)
        deadline = time.monotonic() + 15
        while observe(root)['state'] != 'offline' and time.monotonic() < deadline:
            time.sleep(0.05)
        assert observe(root)['state'] == 'offline'
    finally:
        (tmp_path / 'stop').touch()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_default_launcher_asks_for_current_data_when_selection_exists(tmp_path):
    from newsrs.dataset_selection import MARKER
    from newsrs.flatpak_worker_launcher import APP_ID
    root, env, command = setup_process(tmp_path)
    base = tmp_path / '.var' / 'app' / APP_ID / 'data' / 'newsrs'
    base.mkdir(parents=True, mode=0o700)
    (base / MARKER).write_text('{}')
    env.update(HOME=str(tmp_path), TEST_CHOSEN_DATA=str(root))
    # The desktop shortcut supplies no explicit path. A selected directory,
    # not the default root or the next-launch marker, receives the worker.
    process = subprocess.Popen(command[:-2], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_until(lambda: (tmp_path / 'ready').exists(), process)
        assert (tmp_path / 'question').exists()
        assert observe(root)['state'] == 'recent'
        assert not (base / 'newsrs.sqlite3').exists()
        (tmp_path / 'stop').touch()
        output = process.communicate(timeout=35)
        assert process.returncode == 0, output
    finally:
        (tmp_path / 'stop').touch()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
    (tmp_path / 'ready').unlink()
    env.pop('TEST_CHOSEN_DATA')
    cancelled = subprocess.run(command[:-2], env=env, capture_output=True, text=True, timeout=10)
    assert cancelled.returncode == 0
    assert not (tmp_path / 'ready').exists()
    assert observe(root)['state'] == 'offline'
    assert not (base / 'newsrs.sqlite3').exists()
    env.update(TEST_CANCEL_QUESTION='1', TEST_CHOSEN_DATA=str(root))
    cancelled = subprocess.run(command[:-2], env=env, capture_output=True, text=True, timeout=10)
    assert cancelled.returncode == 0
    assert not (tmp_path / 'ready').exists()
    assert observe(root)['state'] == 'offline'


def test_default_launcher_uses_running_desktop_dataset_instead_of_next_selection(tmp_path):
    from newsrs.dataset_selection import MARKER
    from newsrs.flatpak_worker_launcher import APP_ID
    from newsrs.running_dataset import publish_running_dataset

    _, env, command = setup_process(tmp_path)
    base = tmp_path / '.var' / 'app' / APP_ID / 'data' / 'newsrs'
    base.mkdir(parents=True, mode=0o700)
    upgrade_database(base / 'newsrs.sqlite3')
    restores = base / 'restores'
    restores.mkdir(mode=0o700)
    active = restores / str(uuid4())
    active.mkdir(mode=0o700)
    upgrade_database(active / 'newsrs.sqlite3')
    # A pending selection must not override the live desktop dataset.
    (base / MARKER).write_text('{}')
    env['HOME'] = str(tmp_path)
    with publish_running_dataset(base, active) as published:
        assert published
        process = subprocess.Popen(command[:-2], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            wait_until(lambda: (tmp_path / 'ready').exists(), process)
            assert not (tmp_path / 'question').exists()
            assert observe(active)['state'] == 'recent'
            assert observe(base)['state'] == 'offline'
            (tmp_path / 'stop').touch()
            output = process.communicate(timeout=35)
            assert process.returncode == 0, output
        finally:
            (tmp_path / 'stop').touch()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def test_missing_database_is_not_created(tmp_path):
    commands = tmp_path / 'bin'
    commands.mkdir()
    zenity = commands / 'zenity'
    zenity.write_text('#!/bin/sh\nexit 0\n')
    zenity.chmod(0o755)
    root = tmp_path / 'absent'
    env = dict(os.environ, PATH=f'{commands}:/usr/bin:/bin', PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    result = subprocess.run([sys.executable, '-s', '-m', 'newsrs.flatpak_worker_launcher', '--data-dir', str(root)],
                            env=env, capture_output=True, text=True, timeout=10)
    assert result.returncode == 1
    assert not root.exists()
