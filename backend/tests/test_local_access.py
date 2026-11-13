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
    from newsrs.migrate import upgrade_database
    data = tmp_path / 'access-data'
    data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data))
    upgrade_database(data / 'newsrs.sqlite3')
    control = AccessControl(*load_access_file(configured), database=data / 'newsrs.sqlite3')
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


def test_new_access_file_takes_effect_on_new_instance_and_invalidates_old_session(protected, configured):
    client, original = protected
    old_token = cookie(login(client))
    new_password = 'nove-synteticke-heslo-2026-xyz'
    replacement = configured.parent / 'access-next.json'
    create_access_file(replacement, new_password)
    # Creating a new file alone does not change the running instance.
    assert client.get('/auth/status', headers={'Cookie': f'{_COOKIE}={old_token}'}).status_code == 200
    assert login(client, new_password).status_code == 401
    # Restart constructs a new control; it does not carry over sessions.
    app.state.access_control = AccessControl(*load_access_file(replacement), database=original.database)
    assert client.get('/auth/status', headers={'Cookie': f'{_COOKIE}={old_token}'}).status_code == 401
    assert login(client, PASSWORD).status_code == 401
    response = login(client, new_password)
    assert response.status_code == 303
    new_token = cookie(response)
    assert client.get('/auth/status', headers={'Cookie': f'{_COOKIE}={new_token}'}).status_code == 200
    assert configured.exists() and replacement.exists()


def test_list_and_revoke_another_session(protected):
    client, control = protected
    first, second = cookie(login(client)), cookie(login(client))
    headers = {'Cookie':f'{_COOKIE}={first}', 'Origin':'http://newsrs.localhost:18765'}
    response = client.get('/auth/sessions', headers=headers)
    assert response.headers['cache-control'] == 'no-store'
    sessions = response.json()['sessions']
    assert len(sessions) == 2 and sum(item['current'] for item in sessions) == 1
    assert all(set(item) == {'id','current','age_seconds','idle_seconds'} for item in sessions)
    assert first not in response.text and second not in response.text
    own = next(item['id'] for item in sessions if item['current'])
    other = next(item['id'] for item in sessions if not item['current'])
    assert client.post('/auth/sessions/revoke', headers=headers, json={'id':own}).status_code == 409
    assert client.post('/auth/sessions/revoke', headers={**headers, 'Origin':'https://evil.example'}, json={'id':other}).status_code == 403
    assert client.post('/auth/sessions/revoke', headers=headers, json={'id':'x'}).status_code == 400
    assert client.post('/auth/sessions/revoke', headers=headers, json={'id':other}).json() == {'revoked':True, 'recorded':True}
    assert client.get('/auth/status', headers={'Cookie':f'{_COOKIE}={second}'}).status_code == 401
    assert client.get('/auth/status', headers=headers).status_code == 200
    assert client.post('/auth/sessions/revoke', headers=headers, json={'id':other}).status_code == 409
    assert [item['current'] for item in client.get('/auth/sessions', headers=headers).json()['sessions']] == [True]
    events = client.get('/api/v1/access-events', headers=headers).json()['events']
    assert any(item['action'] == 'logout' and item['session_ref'] == other for item in events)


def test_session_revocation_survives_audit_failure_and_unauthorized_is_denied(protected, monkeypatch):
    client, control = protected
    first, second = cookie(login(client)), cookie(login(client))
    headers = {'Cookie':f'{_COOKIE}={first}', 'Origin':'http://newsrs.localhost:18765'}
    sessions = client.get('/auth/sessions', headers=headers).json()['sessions']
    other = next(item['id'] for item in sessions if not item['current'])
    monkeypatch.setattr(control, 'record', lambda *_args: False)
    result = client.post('/auth/sessions/revoke', headers=headers, json={'id':other})
    assert result.status_code == 503 and result.json() == {'revoked':True, 'recorded':False}
    assert client.get('/auth/sessions', headers={'Cookie':f'{_COOKIE}={second}'}).status_code == 401
    assert client.post('/auth/sessions/revoke', headers={'Cookie':f'{_COOKIE}={second}', 'Origin':'http://newsrs.localhost:18765'}, json={'id':other}).status_code == 401


def test_agent_snapshot_guard_rejects_stale_membership_and_restart(tmp_path):
    control = AccessControl(b'salt', b'verifier', database=tmp_path/'unused.sqlite3')
    first, own = control.issue(0)
    second, other = control.issue(0)
    snapshot = control.agent_snapshot(first)
    assert snapshot is not None
    assert first not in repr(snapshot) and second not in repr(snapshot)
    assert {item['id'] for item in snapshot['sessions']} == {own, other}
    assert control.agent_snapshot('invalid') is None
    version = (snapshot['instance_id'], snapshot['revision'])
    assert control.agent_revoke_other(first, own, *version) == 'current'
    assert control.agent_revoke_other(first, other, *version) == 'revoked'
    assert control.agent_revoke_other(first, other, *version) == 'stale'
    assert not control.authorized(second)
    replacement = AccessControl(b'salt', b'verifier', database=tmp_path/'unused.sqlite3')
    replacement_token, replacement_ref = replacement.issue(0)
    assert replacement.agent_revoke_other(replacement_token, replacement_ref, *version) == 'stale'


def test_agent_snapshot_guard_invalidates_on_expiry_or_concurrent_change(tmp_path, monkeypatch):
    import newsrs.local_access as access
    clock = [100.0]
    monkeypatch.setattr(access.time, 'monotonic', lambda: clock[0])
    control = AccessControl(b'salt', b'verifier', database=tmp_path/'unused.sqlite3')
    first, _ = control.issue(0)
    second, other = control.issue(0)
    snapshot = control.agent_snapshot(first)
    version = (snapshot['instance_id'], snapshot['revision'])
    third, _ = control.issue(0)
    assert control.agent_revoke_other(first, other, *version) == 'stale'
    assert control.authorized(second)
    current = control.agent_snapshot(first)
    clock[0] += 1799
    assert control.authorized(first, touch=True)
    clock[0] += 2
    assert control.agent_revoke_other(first, other, current['instance_id'], current['revision']) == 'stale'
    assert not control.authorized(second) and not control.authorized(third)
    assert control.agent_revoke_other(first, other, current['instance_id'], True) == 'invalid'


@pytest.mark.parametrize('operation', ['authorized', 'sessions', 'issue'])
def test_waiting_session_operations_do_not_expire_newer_sessions(tmp_path, monkeypatch, operation):
    from threading import Event, Lock, Thread, current_thread
    import newsrs.local_access as access

    ready, resume = Event(), Event()
    class ControlledLock:
        def __init__(self): self.lock = Lock()
        def __enter__(self):
            if current_thread().name == 'waiting-request':
                ready.set()
                if not resume.wait(5): raise RuntimeError('Test synchronization timed out')
            self.lock.acquire()
        def __exit__(self, *_args): self.lock.release()

    clock = [10.0]
    monkeypatch.setattr(access.time, 'monotonic', lambda: clock[0])
    control = AccessControl(b'salt', b'verifier', database=tmp_path/'unused.sqlite3')
    control._lock = ControlledLock()
    first, _ = control.issue(0)
    clock[0] = 20.0
    results = []
    def request():
        results.append(control.issue(0) if operation == 'issue' else getattr(control, operation)(first))
    worker = Thread(target=request, name='waiting-request')
    worker.start()
    try:
        assert ready.wait(5)
        clock[0] = 30.0
        second, _ = control.issue(0)
    finally:
        resume.set(); worker.join(timeout=5)
    assert not worker.is_alive() and results and results[0]
    assert control.authorized(first) and control.authorized(second)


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
    assert client.get('/api/v1/access-events').status_code == 401
    assert client.get('/api/v1/alert-thresholds').status_code == 401
    assert client.get('/api/v1/alert-history').status_code == 401
    assert client.get('/api/v1/live-alert-history').status_code == 401
    assert client.get('/api/v1/backups/verification').status_code == 401
    assert client.get('/api/v1/backups/agent-uploads').status_code == 401
    assert client.get('/api/v1/backups/agent-uploads/00000000-0000-0000-0000-000000000000/evidence').status_code == 401
    assert client.post('/api/v1/backups/agent-uploads/00000000-0000-0000-0000-000000000000/cancel').status_code == 401
    assert client.get('/api/v1/agent-work-link-cleanup/settings').status_code == 401
    assert client.post('/api/v1/agent-work-link-cleanup/requests/00000000-0000-0000-0000-000000000000/accept').status_code == 401
    assert client.get('/api/v1/backups/verification/leftovers').status_code == 401
    assert client.post('/api/v1/backups/verification/leftovers/remove',json={'name':'.newsrs-verify-12345678','token':'a'*32,'revision':'b'*64,'confirmed':True}).status_code == 401
    assert client.post('/api/v1/backups/00000000-0000-0000-0000-000000000000/verify').status_code == 401
    assert client.get('/api/v1/text-plugin-registry').status_code == 401
    assert client.post('/api/v1/text-plugin-registry/inspect', json={'path':'/tmp/manifest.json'}).status_code == 401
    assert client.post('/api/v1/text-plugin-registry/add', json={}).status_code == 401
    assert client.post('/api/v1/text-plugin-registry/remove', json={}).status_code == 401
    assert client.get('/api/v1/backups/selection').status_code == 401
    assert client.post('/api/v1/backups/selection', json={'target': 'original', 'expected_revision': None}).status_code == 401
    assert client.get('/api/v1/workflow/articles/00000000-0000-0000-0000-000000000000/lyrics').status_code == 401
    assert client.get('/api/v1/music/recovery/unregistered/00000000-0000-0000-0000-000000000000/partials').status_code == 401
    assert client.get('/api/v1/lyric-generations/plugins').status_code == 401
    assert client.put('/api/v1/alert-thresholds', json={'revision':0, 'disk_warning_mib':1024, 'disk_critical_mib':256, 'gpu_warning_c':85, 'gpu_critical_c':95}).status_code == 401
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
    history = client.get('/api/v1/live-alert-history', headers=headers)
    assert history.status_code == 200 and 'no-store' in history.headers['cache-control']
    assert client.get('/api/v1/feeds', headers={**headers,'Host':'127.0.0.1:18765'}).status_code == 403
    assert client.post('/api/v1/feeds', headers={**headers,'Origin':'https://evil.example'}, json={'title':'x','url':'https://example.org'}).status_code == 403
    result = client.post('/auth/logout', headers={**headers,'Origin':'http://newsrs.localhost:18765'})
    assert result.status_code == 200 and result.json() == {'logged_out':True, 'recorded':True}
    assert client.get('/api/v1/live-alert-history', headers=headers).status_code == 401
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
    control._sessions[digest] = (now, now - 1801, 'a' * 32)
    assert not control.authorized(second)
    third, _ = control.issue(control.generation())
    digest = hashlib.sha256(third.encode('ascii')).digest()
    control._sessions[digest] = (now - 12 * 3600 - 1, now, 'b' * 32)
    assert not control.authorized(third)


def test_background_requests_do_not_extend_idle_but_explicit_activity_does(protected):
    client, control = protected
    token = cookie(login(client))
    digest = hashlib.sha256(token.encode('ascii')).digest()
    created, _, reference = control._sessions[digest]
    old_activity = time.monotonic() - 300
    control._sessions[digest] = (created, old_activity, reference)
    headers = {'Cookie':f'{_COOKIE}={token}'}
    assert client.get('/auth/status', headers=headers).status_code == 200
    assert client.get('/api/v1/feeds', headers=headers).status_code == 200
    # A periodic POST must not count as human activity either.
    assert client.post('/api/v1/playback/lease/heartbeat', headers=headers, json={}).status_code == 422
    assert control._sessions[digest][1] == old_activity
    assert client.post('/auth/activity', headers={**headers, 'Origin':'https://evil.example'}).status_code == 403
    assert control._sessions[digest][1] == old_activity
    response = client.post('/auth/activity', headers={**headers, 'Origin':'http://newsrs.localhost:18765'})
    assert response.status_code == 200 and response.json() == {'active':True}
    assert control._sessions[digest][1] > old_activity
    control._sessions[digest] = (created, time.monotonic() - 1801, reference)
    assert client.post('/auth/activity', headers=headers).status_code == 401
    assert client.get('/api/v1/feeds', headers=headers).status_code == 401


def test_access_history_records_outcomes_without_password_or_session_token(protected):
    import sqlite3
    client, control = protected
    assert login(client, 'wrong-secret-input').status_code == 401
    response = login(client)
    token = cookie(response)
    headers = {'Cookie':f'{_COOKIE}={token}'}
    first = client.get('/api/v1/access-events?limit=1', headers=headers).json()
    assert len(first['events']) == 1 and first['events'][0]['action'] == 'login_accepted'
    session_ref = first['events'][0]['session_ref']
    assert session_ref and session_ref != token and first['next_before']
    second = client.get('/api/v1/access-events', params={'limit':1,'before':first['next_before']}, headers=headers).json()
    assert second['events'][0]['action'] == 'login_rejected' and second['events'][0]['session_ref'] is None
    assert client.get('/api/v1/access-events?limit=0', headers=headers).status_code == 422
    assert client.post('/auth/logout', headers={**headers, 'Origin':'http://newsrs.localhost:18765'}).json()['recorded'] is True
    with sqlite3.connect(control.database) as db:
        rows = db.execute('SELECT action,session_ref FROM access_events ORDER BY id').fetchall()
        assert rows == [('login_rejected',None),('login_accepted',session_ref),('logout',session_ref)]
        dump = '\n'.join(db.iterdump())
        assert 'wrong-secret-input' not in dump and PASSWORD not in dump and token not in dump


def test_logging_failure_denies_login_but_does_not_prevent_logout(protected, monkeypatch):
    client, control = protected
    real_record = control.record
    monkeypatch.setattr(control, 'record', lambda *_args: False)
    result = login(client)
    assert result.status_code == 503 and 'set-cookie' not in result.headers and not control._sessions
    monkeypatch.setattr(control, 'record', real_record)
    token = cookie(login(client))
    monkeypatch.setattr(control, 'record', lambda *_args: False)
    headers = {'Cookie':f'{_COOKIE}={token}', 'Origin':'http://newsrs.localhost:18765'}
    result = client.post('/auth/logout', headers=headers)
    assert result.status_code == 503 and result.json() == {'logged_out':True,'recorded':False}
    assert not control.authorized(token)


def test_missing_journal_blocks_login_and_still_revokes_logout(protected):
    import sqlite3
    client, control = protected
    token = cookie(login(client))
    with sqlite3.connect(control.database) as db:
        db.execute('DROP TABLE access_events')
    denied = login(client)
    assert denied.status_code == 503 and 'set-cookie' not in denied.headers
    headers = {'Cookie':f'{_COOKIE}={token}', 'Origin':'http://newsrs.localhost:18765'}
    result = client.post('/auth/logout', headers=headers)
    assert result.status_code == 503 and result.json() == {'logged_out':True,'recorded':False}
    assert not control.authorized(token)


def test_logout_all_revokes_each_session_and_fences_pending_login(protected):
    import sqlite3
    client, control = protected
    first = cookie(login(client))
    second, second_ref = control.issue(control.generation())
    assert control.record('login_accepted', second_ref)
    generation = control.generation()
    headers = {'Cookie':f'{_COOKIE}={first}', 'Origin':'http://newsrs.localhost:18765'}
    assert client.post('/auth/logout-all', headers={**headers, 'Origin':'https://evil.example'}).status_code == 403
    assert control.authorized(first) and control.authorized(second)
    response = client.post('/auth/logout-all', headers=headers)
    assert response.status_code == 200 and response.json() == {'logged_out':True, 'recorded':True}
    assert not control.authorized(first) and not control.authorized(second)
    assert control.issue(generation) is None
    assert client.get('/auth/status', headers={'Cookie':f'{_COOKIE}={second}'}).status_code == 401
    with sqlite3.connect(control.database) as db:
        records = db.execute("SELECT action,session_ref FROM access_events ORDER BY id").fetchall()
    assert len([r for r in records if r[0] == 'logout']) == 2
    assert {r[1] for r in records if r[0] == 'logout'} == {r[1] for r in records if r[0] == 'login_accepted'}
    assert first not in str(records) and second not in str(records)
    assert login(client).status_code == 303


def test_logout_all_still_revokes_sessions_when_history_fails(protected, monkeypatch):
    client, control = protected
    first = cookie(login(client))
    second, _ = control.issue(control.generation())
    monkeypatch.setattr(control, 'record', lambda *_args: False)
    response = client.post('/auth/logout-all', headers={'Cookie':f'{_COOKIE}={first}', 'Origin':'http://newsrs.localhost:18765'})
    assert response.status_code == 503 and response.json() == {'logged_out':True, 'recorded':False}
    assert not control.authorized(first) and not control.authorized(second)


def test_logout_all_rejects_login_already_being_verified(protected, monkeypatch):
    from threading import Event, Thread
    client, control = protected
    token = cookie(login(client))
    entered, release = Event(), Event()
    def pending(_password):
        entered.set()
        assert release.wait(5)
        return 'accepted'
    monkeypatch.setattr(control, 'verify', pending)
    result = []
    def concurrent_login():
        result.append(client.post('/auth/login', data={'password':PASSWORD}, headers={'Origin':'http://newsrs.localhost:18765'}))
    thread = Thread(target=concurrent_login)
    thread.start()
    try:
        assert entered.wait(5)
        response = client.post('/auth/logout-all', headers={'Cookie':f'{_COOKIE}={token}', 'Origin':'http://newsrs.localhost:18765'})
        assert response.status_code == 200
    finally:
        release.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert len(result) == 1 and result[0].status_code == 503
    assert not control._sessions


def test_rate_limited_attempts_produce_one_coalesced_event(protected):
    import sqlite3
    client, control = protected
    for _ in range(5): assert login(client, 'wrong').status_code == 401
    for _ in range(4): assert login(client, 'wrong').status_code == 429
    with sqlite3.connect(control.database) as db:
        counts = dict(db.execute('SELECT action,count(*) FROM access_events GROUP BY action'))
    assert counts == {'login_rejected':5,'login_limited':1}


def test_unavailable_password_check_is_not_reported_as_wrong_password(protected, monkeypatch):
    import sqlite3
    client, control = protected
    def unavailable(*_args):
        raise MemoryError
    monkeypatch.setattr('newsrs.local_access._derive', unavailable)
    response = login(client)
    assert response.status_code == 503 and 'set-cookie' not in response.headers
    with sqlite3.connect(control.database) as db:
        assert db.execute('SELECT action,session_ref FROM access_events').fetchall() == [('login_error',None)]


def test_access_history_pagination_keeps_position_when_new_event_arrives(protected):
    client, control = protected
    for _ in range(35): assert control.record('login_rejected')
    token, _ = control.issue(control.generation())
    headers = {'Cookie':f'{_COOKIE}={token}'}
    first = client.get('/api/v1/access-events?limit=30', headers=headers).json()
    assert len(first['events']) == 30 and first['next_before']
    assert control.record('login_rejected')
    older = client.get('/api/v1/access-events', params={'limit':30,'before':first['next_before']}, headers=headers).json()
    ids = [item['id'] for item in first['events'] + older['events']]
    assert len(ids) == len(set(ids)) == 35 and ids == sorted(ids, reverse=True)
    assert older['next_before'] is None


def test_default_unprotected_status(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path / 'unused-data'))
    with TestClient(app) as client:
        assert client.get('/auth/status').json() == {'enabled':False}
        assert client.get('/api/v1/health').status_code == 200
