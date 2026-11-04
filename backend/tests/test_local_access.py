import hashlib
import json
import os
import sys
import time

from fastapi.testclient import TestClient
import pytest

from newsrs.local_access import (AccessControl, LocalUIError, _COOKIE, _derive, create_access_file,
                                 load_access_file)
from newsrs.main import app

PASSWORD = 'synteticke-heslo-2026-xyz'
pytestmark = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Access-file protection currently requires Linux')


@pytest.fixture
def configured(tmp_path):
    private = tmp_path / 'private'
    private.mkdir(mode=0o700)
    path = private / 'access.json'
    create_access_file(path, PASSWORD)
    return path


@pytest.fixture
def protected(configured, tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path / 'unused-data'))
    control = AccessControl(*load_access_file(configured))
    app.state.access_control = control
    app.state.access_origin = 'http://newsrs.localhost:18765'
    try:
        with TestClient(app, base_url='http://newsrs.localhost:18765', follow_redirects=False) as client:
            yield client, control
    finally:
        del app.state.access_control
        del app.state.access_origin


def login(client, password=PASSWORD, **kwargs):
    return client.post('/auth/login', data={'password':password}, headers={'Origin':'http://newsrs.localhost:18765'}, **kwargs)


def cookie(response):
    from http.cookies import SimpleCookie
    c = SimpleCookie(); c.load(response.headers['set-cookie'])
    return c[_COOKIE].value


def test_private_file_is_salted_and_never_overwrites(configured):
    raw = configured.read_bytes()
    assert PASSWORD.encode() not in raw
    assert os.stat(configured).st_mode & 0o777 == 0o600
    salt, verifier = load_access_file(configured)
    assert verifier == _derive(PASSWORD.encode(), salt)
    with pytest.raises(LocalUIError):
        create_access_file(configured, PASSWORD)
    assert configured.read_bytes() == raw
    other = configured.with_name('other.json')
    create_access_file(other, PASSWORD)
    assert load_access_file(other) != (salt, verifier)


def test_file_rejects_unsafe_permissions_symlinks_and_modified_data(configured):
    original = configured.read_text()
    configured.chmod(0o644)
    with pytest.raises(LocalUIError): load_access_file(configured)
    configured.chmod(0o600)
    link = configured.with_name('link')
    link.symlink_to(configured)
    with pytest.raises(LocalUIError): load_access_file(link)
    hardlink = configured.with_name('hardlink')
    os.link(configured, hardlink)
    with pytest.raises(LocalUIError): load_access_file(configured)
    hardlink.unlink()
    value = json.loads(original); value['n'] = 2
    configured.write_text(json.dumps(value))
    with pytest.raises(LocalUIError): load_access_file(configured)
    configured.write_text(original)
    configured.parent.chmod(0o755)
    with pytest.raises(LocalUIError): load_access_file(configured)


def test_invalid_access_file_prevents_server_start(tmp_path, monkeypatch):
    import subprocess
    from newsrs.migrate import upgrade_database
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    (tmp_path / 'index.html').write_text('synthetic UI')
    result = subprocess.run([sys.executable, '-m', 'newsrs.local_ui', '--web-dir', str(tmp_path),
                             '--access-file', str(tmp_path / 'missing.json')], capture_output=True, text=True, timeout=10)
    assert result.returncode == 2 and 'Soubor přístupu není platný' in result.stderr


def test_rejects_short_password_and_relative_path(tmp_path):
    with pytest.raises(ValueError): create_access_file(tmp_path / 'one', 'short')
    with pytest.raises(ValueError): create_access_file(tmp_path / 'one', ' ' * 20)
    with pytest.raises(LocalUIError): create_access_file(__import__('pathlib').Path('relative'), PASSWORD)
    assert not (tmp_path / 'one').exists()


def test_access_file_rejects_unsafe_writable_ancestor(tmp_path):
    public = tmp_path / 'writable'
    public.mkdir(mode=0o777)
    public.chmod(0o777)
    private = public / 'private'
    private.mkdir(mode=0o700)
    with pytest.raises(LocalUIError):
        create_access_file(private / 'access.json', PASSWORD)


def test_setup_cli_reads_secret_without_terminal_echo(tmp_path):
    import pty
    import select
    private = tmp_path / 'private-tty'
    private.mkdir(mode=0o700)
    output_path = private / 'access.json'
    pid, fd = pty.fork()
    if pid == 0:
        os.execv(sys.executable, [sys.executable, '-m', 'newsrs.local_access', str(output_path)])
    output = bytearray(); first_sent = False; second_sent = False; status = None
    deadline = time.monotonic() + 20
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd], [], [], .1)
            if ready:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    chunk = b''
                output.extend(chunk)
                if not first_sent and b'15 znak' in output:
                    os.write(fd, (PASSWORD + '\n').encode()); first_sent = True
                if not second_sent and 'Zopakujte heslo:'.encode() in output:
                    os.write(fd, (PASSWORD + '\n').encode()); second_sent = True
            done, wait_status = os.waitpid(pid, os.WNOHANG)
            if done:
                status = wait_status
                break
        assert status is not None and os.waitstatus_to_exitcode(status) == 0
        while select.select([fd], [], [], 0)[0]:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            output.extend(chunk)
        assert first_sent and second_sent and PASSWORD.encode() not in output
        assert load_access_file(output_path)[1]
    finally:
        os.close(fd)
        if status is None:
            os.kill(pid, 9)
            os.waitpid(pid, 0)


def test_setup_cli_rejects_noninteractive_input(tmp_path):
    import subprocess
    output = tmp_path / 'access.json'
    result = subprocess.run([sys.executable, '-m', 'newsrs.local_access', str(output)],
                            input=PASSWORD + '\n' + PASSWORD + '\n', text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 2 and not output.exists()
    assert PASSWORD not in result.stdout and PASSWORD not in result.stderr


def test_requires_login_for_app_and_api_and_restricts_origin_and_host(protected):
    client, control = protected
    assert client.get('/').status_code == 303
    assert client.get('/api/v1/feeds').status_code == 401
    assert client.post('/api/v1/feeds', json={'title':'x','url':'https://example.org'}).status_code == 401
    assert client.get('/api/v1/health').status_code == 200
    assert client.get('/auth/login').status_code == 200
    assert client.post('/auth/login', data={'password':PASSWORD}, headers={'Origin':'https://evil.example'}).status_code == 403
    assert client.get('/auth/login', headers={'Host':'127.0.0.1:18765'}).status_code == 403
    assert client.get('/api/v1/feeds', headers={'Host':'127.0.0.1:18765'}).status_code == 403
    assert client.get('/auth/login', headers={'Host':'evil.example'}).status_code == 403
    result = login(client, 'wrong')
    assert result.status_code == 401 and 'wrong' not in result.text
    result = login(client)
    assert result.status_code == 303
    header = result.headers['set-cookie'].lower()
    assert 'secure' in header and 'httponly' in header and 'samesite=strict' in header and 'path=/' in header
    assert PASSWORD not in str(result.headers) and PASSWORD not in result.text
    token = cookie(result)
    assert token not in repr(control._sessions)
    headers = {'Cookie':f'{_COOKIE}={token}'}
    response = client.get('/api/v1/health', headers=headers)
    assert response.headers['cache-control'] == 'no-store'
    assert client.get('/auth/status', headers=headers).json() == {'enabled':True}
    assert client.get('/api/v1/feeds', headers={**headers,'Host':'127.0.0.1:18765'}).status_code == 403
    assert client.post('/api/v1/feeds', headers={**headers,'Origin':'https://evil.example'}, json={'title':'x','url':'https://example.org'}).status_code == 403
    result = client.post('/auth/logout', headers={**headers,'Origin':'http://newsrs.localhost:18765'})
    assert result.status_code == 200 and result.json() == {'logged_out':True}
    assert client.get('/auth/status', headers=headers).status_code == 401


def test_bounded_form_and_throttled_logins(protected):
    client, _ = protected
    assert client.post('/auth/login', content=b'x' * 4097, headers={'Content-Type':'application/x-www-form-urlencoded'}).status_code == 413
    assert client.post('/auth/login', content='password=a&password=b', headers={'Content-Type':'application/x-www-form-urlencoded'}).status_code == 400
    for _ in range(5): assert login(client, 'wrong').status_code == 401
    assert login(client).status_code == 429


def test_session_expiry_and_reauthentication_revokes_previous(protected):
    client, control = protected
    first = cookie(login(client))
    old_header = {'Cookie':f'{_COOKIE}={first}'}
    again = client.post('/auth/login', data={'password':PASSWORD}, headers={**old_header, 'Origin':'http://newsrs.localhost:18765'})
    second = cookie(again)
    assert first != second and not control.authorized(first) and control.authorized(second)
    digest = hashlib.sha256(second.encode('ascii')).digest()
    now = time.monotonic()
    control._sessions[digest] = (now, now - 1801)
    assert not control.authorized(second)
    third = control.issue()
    digest = hashlib.sha256(third.encode('ascii')).digest()
    control._sessions[digest] = (now - 12 * 3600 - 1, now)
    assert not control.authorized(third)


def test_default_unprotected_status(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path / 'unused-data'))
    with TestClient(app) as client:
        assert client.get('/auth/status').json() == {'enabled':False}
        assert client.get('/api/v1/health').status_code == 200
