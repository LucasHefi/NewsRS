import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import httpx
import pytest

from newsrs import desktop_launcher
from newsrs.local_ui import LocalUIError, check_database


def test_first_run_decline_does_not_create_directory(tmp_path, monkeypatch):
    path = tmp_path / 'data' / 'newsrs.sqlite3'
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *args, **kwargs: False)
    assert not desktop_launcher.prepare_database(path)
    assert not path.parent.exists()


def test_new_database_is_complete_and_private(tmp_path, monkeypatch):
    path = tmp_path / 'data' / 'newsrs.sqlite3'
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *args, **kwargs: True)
    assert desktop_launcher.prepare_database(path)
    check_database(path)
    assert path.stat().st_mode & 0o777 == 0o600
    assert not list(path.parent.glob('.newsrs-init-*'))


def test_existing_database_is_not_migrated(tmp_path, monkeypatch):
    path = tmp_path / 'newsrs.sqlite3'
    with sqlite3.connect(path) as database:
        database.execute('CREATE TABLE alembic_version (version_num TEXT)')
        database.execute("INSERT INTO alembic_version VALUES ('old')")
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *args, **kwargs: pytest.fail('Unexpected prompt'))
    with pytest.raises(LocalUIError, match='nemá očekávané schéma'):
        desktop_launcher.prepare_database(path)
    with sqlite3.connect(path) as database:
        assert database.execute('SELECT version_num FROM alembic_version').fetchall() == [('old',)]


def test_database_created_during_setup_is_not_overwritten(tmp_path, monkeypatch):
    path = tmp_path / 'data' / 'newsrs.sqlite3'
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *args, **kwargs: True)
    real_link = os.link

    def racing_link(source, destination):
        path.write_text('existing user data')
        return real_link(source, destination)

    monkeypatch.setattr(desktop_launcher.os, 'link', racing_link)
    with pytest.raises(LocalUIError, match='mezitím vznikla'):
        desktop_launcher.prepare_database(path)
    assert path.read_text() == 'existing user data'
    assert sorted(p.name for p in path.parent.iterdir()) == ['newsrs.sqlite3']


def test_failed_initialization_does_not_leave_database(tmp_path, monkeypatch):
    path = tmp_path / 'data' / 'newsrs.sqlite3'
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *args, **kwargs: True)

    def fail(candidate):
        candidate.write_text('partial')
        raise RuntimeError('test failure')

    monkeypatch.setattr(desktop_launcher, 'upgrade_database', fail)
    with pytest.raises(LocalUIError, match='nepodařilo připravit'):
        desktop_launcher.prepare_database(path)
    assert not path.exists()
    assert not list(path.parent.iterdir())


def test_second_desktop_instance_is_refused(tmp_path):
    path = tmp_path / 'newsrs.sqlite3'
    with desktop_launcher.desktop_lock(path):
        with pytest.raises(LocalUIError, match='už s touto databází běží'):
            with desktop_launcher.desktop_lock(path):
                pytest.fail('Second instance acquired lock')
    with desktop_launcher.desktop_lock(path):
        pass


@pytest.mark.parametrize('native', [False, True])
def test_desktop_runs_on_owned_port_and_stops(tmp_path, native):
    web = tmp_path / 'web'
    web.mkdir()
    (web / 'index.html').write_text('<h1>NewsRS desktop test</h1>')
    commands = tmp_path / 'bin'
    commands.mkdir()
    zenity = commands / 'zenity'
    zenity.write_text('#!/bin/sh\ncase "$1" in\n --question) exit 0;;\n --info) : > "$TEST_DIR/ready"; while [ ! -e "$TEST_DIR/stop" ]; do /bin/sleep 0.05; done; exit 0;;\n *) printf "%s" "$*" > "$TEST_DIR/error"; exit 1;;\nesac\n')
    opener = commands / 'xdg-open'
    opener.write_text('#!/bin/sh\nprintf "%s" "$1" > "$TEST_DIR/url"\n')
    zenity.chmod(0o755)
    opener.chmod(0o755)
    window = commands / 'newsrs-window'
    window.write_text('#!/bin/sh\nprintf "%s" "$1" > "$TEST_DIR/url"\n: > "$TEST_DIR/ready"\n'
                      'while [ ! -e "$TEST_DIR/stop" ]; do /bin/sleep 0.05; done\n')
    window.chmod(0o755)
    env = dict(os.environ, PATH=f'{commands}:/usr/bin:/bin', TEST_DIR=str(tmp_path),
               NEWSRS_DATA_DIR=str(tmp_path / 'data'), PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    args = [sys.executable, '-m', 'newsrs.desktop_launcher', '--web-dir', str(web)]
    if native:
        args.extend(('--native-window', str(window)))
    process = subprocess.Popen(args,
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 20
        while not (tmp_path / 'ready').exists() or not (tmp_path / 'url').exists():
            if process.poll() is not None:
                raise AssertionError((process.communicate(), (tmp_path / 'error').read_text() if (tmp_path / 'error').exists() else ''))
            if time.monotonic() > deadline:
                pytest.fail('Desktop service did not become ready')
            time.sleep(0.05)
        url = (tmp_path / 'url').read_text()
        assert url.startswith('http://127.0.0.1:')
        with httpx.Client(trust_env=False, timeout=5) as client:
            assert 'NewsRS desktop test' in client.get(url).text
            assert client.get(url + '/api/v1/health').json()['service'] == 'newsrs-backend'
            assert client.post(url + '/api/v1/feeds', headers={'Origin': url}, json={}).status_code == 422
            assert client.post(url + '/api/v1/feeds', headers={'Origin': 'http://localhost:5173'}, json={}).status_code == 403
            assert client.post(url + '/api/v1/feeds', headers={'Origin': 'https://example.org'}, json={}).status_code == 403
        (tmp_path / 'stop').touch()
        stdout, stderr = process.communicate(timeout=40)
        assert process.returncode == 0, (stdout, stderr)
        with httpx.Client(trust_env=False, timeout=1) as client:
            with pytest.raises(httpx.ConnectError):
                client.get(url)
        check_database(tmp_path / 'data' / 'newsrs.sqlite3')
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)
