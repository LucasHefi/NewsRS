import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from newsrs.local_ui import LocalUIError, check_database, mount_web
from newsrs.main import app
from newsrs.migrate import upgrade_database


def test_database_preflight_is_read_only_and_requires_current_schema(tmp_path):
    database = tmp_path / 'newsrs.sqlite3'
    with pytest.raises(LocalUIError, match='Databáze není připravená'):
        check_database(database)
    assert not database.exists()
    with sqlite3.connect(database) as connection:
        connection.execute('CREATE TABLE alembic_version (version_num VARCHAR(64) NOT NULL)')
        connection.execute("INSERT INTO alembic_version VALUES ('old')")
    with pytest.raises(LocalUIError, match='nemá očekávané schéma'):
        check_database(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute('SELECT version_num FROM alembic_version').fetchall() == [('old',)]
    database.unlink()
    upgrade_database(database)
    check_database(database)


def test_missing_database_exits_without_creating_it(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path / 'missing'))
    result = subprocess.run([sys.executable, '-m', 'newsrs.local_ui', '--web-dir', str(tmp_path)],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 2 and 'Databáze není připravená' in result.stderr
    assert not (tmp_path / 'missing').exists()


def test_local_build_serves_api_and_rejects_unsafe_host_origin_and_symlink(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    build = tmp_path / 'build'
    build.mkdir()
    (build / 'index.html').write_text('<h1>NewsRS test</h1>')
    (build / 'app.js').write_text('test')
    (tmp_path / 'secret').write_text('not in the build')
    (build / 'leak').symlink_to(tmp_path / 'secret')
    original_routes = list(app.router.routes)
    try:
        mount_web(app, build)
        with TestClient(app) as client:
            assert 'NewsRS test' in client.get('/').text
            assert client.get('/app.js').text == 'test'
            assert client.get('/api/v1/health').json()['service'] == 'newsrs-backend'
            assert client.get('/api/v1/not-found').status_code == 404
            assert client.get('/leak').status_code == 404
            assert client.get('/', headers={'Host': 'untrusted.example'}).status_code == 400
            assert client.post('/api/v1/feeds', headers={'Origin': 'https://untrusted.example'},
                               json={'title': 'test', 'url': 'https://example.org/rss'}).status_code == 403
    finally:
        app.router.routes[:] = original_routes


def test_missing_web_build_cannot_be_mounted(tmp_path):
    from fastapi import FastAPI
    application = FastAPI()
    before = len(application.router.routes)
    with pytest.raises(LocalUIError, match='Sestavené rozhraní'):
        mount_web(application, tmp_path)
    assert len(application.router.routes) == before


def test_development_server_respects_same_desktop_lock(tmp_path, monkeypatch):
    from newsrs.app_lock import desktop_lock
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    path = tmp_path / 'newsrs.sqlite3'
    upgrade_database(path)
    (tmp_path / 'index.html').write_text('test')
    with desktop_lock(path):
        result = subprocess.run([sys.executable, '-m', 'newsrs.local_ui', '--web-dir', str(tmp_path)],
                                capture_output=True, text=True, timeout=10)
    assert result.returncode == 2
    assert 'už s touto databází běží' in result.stderr
