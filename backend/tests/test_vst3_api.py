from fastapi.testclient import TestClient
from contextlib import contextmanager
import pytest

from newsrs import vst3_api
from newsrs.main import app
from newsrs.vst3_process import Vst3Error


def client(): return TestClient(app, client=('127.0.0.1', 1234))
def payload(): return {'host_path':'/tmp/vst3-host','plugin_path':'/tmp/Fake.vst3','confirmed':True}


@pytest.fixture(autouse=True)
def fake_snapshot(monkeypatch, tmp_path):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    @contextmanager
    def stage(host, plugin):
        yield {'host':host,'plugin':plugin,'signature':'a'*64}
    monkeypatch.setattr(vst3_api, 'stage_vst3', stage)


def test_scan_returns_classes_without_exposing_paths(monkeypatch):
    calls=[]
    monkeypatch.setattr(vst3_api, 'scan_vst3_classes', lambda host, plugin: calls.append((host,plugin)) or [
        {'class_id':'0123456789ABCDEF0123456789ABCDEF','name':'Test','vendor':'Example','version':'1'}])
    response=client().post('/api/v1/vst3/scan',json=payload())
    assert response.status_code==200 and response.headers['cache-control']=='no-store'
    assert response.json()['classes'][0]['name']=='Test' and response.json()['compatibility_verified'] is False
    assert response.json()['snapshot_signature']=='a'*64
    assert '/tmp/' not in response.text and calls==[('/tmp/vst3-host','/tmp/Fake.vst3')]


def test_scan_requires_confirmation_local_origin_and_absolute_paths(monkeypatch):
    calls=[]
    monkeypatch.setattr(vst3_api, 'scan_vst3_classes', lambda *x: calls.append(x) or [])
    c=client()
    assert c.post('/api/v1/vst3/scan',json={**payload(),'confirmed':False}).status_code==422
    assert c.post('/api/v1/vst3/scan',json={**payload(),'host_path':'relative-host'}).status_code==422
    assert c.post('/api/v1/vst3/scan',json={**payload(),'plugin_path':'/tmp/bad\u0000.vst3'}).status_code==422
    assert c.post('/api/v1/vst3/scan',json=payload(),headers={'Origin':'https://evil.invalid'}).status_code==403
    assert c.post('/api/v1/vst3/scan',json=payload(),headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
    assert not calls


def test_scan_error_and_lock_are_bounded(monkeypatch):
    def fail(*_args): raise Vst3Error('Nepodařilo se načíst efekt.')
    monkeypatch.setattr(vst3_api, 'scan_vst3_classes', fail)
    c=client()
    response=c.post('/api/v1/vst3/scan',json=payload())
    assert response.status_code==409 and '/tmp/' not in response.text
    assert vst3_api._scan_lock.acquire(blocking=False)
    try:
        assert c.post('/api/v1/vst3/scan',json=payload()).status_code==409
    finally:
        vst3_api._scan_lock.release()


def test_unavailable_environment_is_reported_and_never_scans(monkeypatch):
    monkeypatch.setattr(vst3_api, '_available', lambda: False)
    monkeypatch.setattr(vst3_api, 'scan_vst3_classes', lambda *_args: pytest.fail('must not run'))
    c=client()
    assert c.get('/api/v1/vst3/status').json()=={'available':False}
    assert c.post('/api/v1/vst3/scan',json=payload()).status_code==409
