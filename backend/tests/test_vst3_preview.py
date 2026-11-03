from contextlib import contextmanager
import asyncio
from pathlib import Path
import shutil
import tempfile

import pytest
from fastapi.testclient import TestClient

from newsrs import vst3_api
from newsrs.main import app
from newsrs.vst3_render import RenderError
from test_job_queue import fixture_queue
from test_playlist import make_track


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    _, engine, queue, spec, setup_client, feed, _, xml, _ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'vst3-preview')
    assert setup_client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code == 201
    local=TestClient(app, client=('127.0.0.1',1234))
    monkeypatch.setattr(vst3_api,'_available',lambda: True)
    @contextmanager
    def stage(_host,_plugin):
        yield {'host':Path('/fake/host'),'plugin':Path('/fake/effect.vst3'),'signature':'a'*64}
    monkeypatch.setattr(vst3_api,'stage_vst3',stage)
    temp_root=tmp_path/'temp';temp_root.mkdir()
    original=tempfile.TemporaryDirectory
    monkeypatch.setattr(vst3_api.tempfile,'TemporaryDirectory',lambda **kw: original(**({'dir':temp_root} | kw)))
    def render(source,target,**_kwargs):
        shutil.copyfile(source,target)
        return {'clipped_samples':0,'latency_samples':0}
    monkeypatch.setattr(vst3_api,'render_wav',render)
    data={'host_path':'/fake/host','plugin_path':'/fake/effect.vst3','confirmed':True,
          'artifact_id':track,'expected_decision_sequence':1,'class_id':'a'*32,'snapshot_signature':'a'*64}
    yield local,setup_client,track,data,temp_root,feed,xml
    engine.dispose()


def test_preview_uses_approved_source_and_cleans_private_files(prepared,tmp_path):
    local,setup,track,data,temp_root,_,_=prepared
    source=tmp_path/'music-artifacts'/f'{track}.wav';before=source.read_bytes()
    response=local.post('/api/v1/vst3/preview',json=data)
    assert response.status_code==200 and response.headers['content-type']=='audio/wav'
    assert response.content==before and response.headers['x-newsrs-clipped-samples']=='0'
    assert response.headers['x-newsrs-latency-samples']=='0'
    assert response.headers['cache-control']=='private, no-store'
    assert source.read_bytes()==before and list(temp_root.iterdir())==[]
    assert setup.get('/api/v1/playlist').json()['entries']==[]
    assert setup.get(f'/api/v1/tracks/{track}/decisions').json()[0]['decision']=='approved'


def test_refuses_unconfirmed_stale_or_changed_effect(prepared,monkeypatch):
    local,setup,track,data,temp_root,_,_=prepared
    monkeypatch.setattr(vst3_api,'render_wav',lambda *_a,**_k:pytest.fail('must not render'))
    assert local.post('/api/v1/vst3/preview',json={**data,'confirmed':False}).status_code==422
    assert local.post('/api/v1/vst3/preview',json={**data,'expected_decision_sequence':2}).status_code==409
    assert local.post('/api/v1/vst3/preview',json={**data,'snapshot_signature':'b'*64}).status_code==409
    assert local.post('/api/v1/vst3/preview',json=data,headers={'Origin':'https://evil.invalid'}).status_code==403
    assert local.post('/api/v1/vst3/preview',json=data,headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
    assert list(temp_root.iterdir())==[]


def test_revoking_approval_during_render_discards_preview(prepared,monkeypatch):
    local,setup,track,data,temp_root,_,_=prepared
    def revoke(source,target,**_kwargs):
        shutil.copyfile(source,target)
        assert setup.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code==201
        return {'clipped_samples':0,'latency_samples':0}
    monkeypatch.setattr(vst3_api,'render_wav',revoke)
    assert local.post('/api/v1/vst3/preview',json=data).status_code==409
    assert list(temp_root.iterdir())==[]


def test_changing_source_file_during_render_discards_preview(prepared,tmp_path,monkeypatch):
    local,_,track,data,temp_root,_,_=prepared
    def change(source,target,**_kwargs):
        shutil.copyfile(source,target)
        with (tmp_path/'music-artifacts'/f'{track}.wav').open('ab') as output: output.write(b'x')
        return {'clipped_samples':0,'latency_samples':0}
    monkeypatch.setattr(vst3_api,'render_wav',change)
    assert local.post('/api/v1/vst3/preview',json=data).status_code==409
    assert list(temp_root.iterdir())==[]


def test_render_failure_does_not_leave_preview(prepared,monkeypatch):
    local,_,_,data,temp_root,_,_=prepared
    def fail(*_args,**_kwargs): raise RenderError('Efekt neodpověděl.')
    monkeypatch.setattr(vst3_api,'render_wav',fail)
    assert local.post('/api/v1/vst3/preview',json=data).status_code==409
    assert list(temp_root.iterdir())==[]


def test_changed_article_blocks_preview(prepared,monkeypatch):
    local,setup,_,data,temp_root,feed,xml=prepared
    monkeypatch.setattr(vst3_api,'render_wav',lambda *_a,**_k:pytest.fail('must not render'))
    xml[0]=b'<rss><channel><item><guid>1</guid><title>Zmenena zprava</title></item></channel></rss>'
    assert setup.post(f'/api/v1/feeds/{feed["id"]}/refresh').status_code==200
    assert local.post('/api/v1/vst3/preview',json=data).status_code==409
    assert list(temp_root.iterdir())==[]


def test_only_one_preview_can_run_at_a_time(prepared):
    local,_,_,data,temp_root,_,_=prepared
    assert vst3_api._render_lock.acquire(blocking=False)
    try:
        assert local.post('/api/v1/vst3/preview',json=data).status_code==409
    finally:
        vst3_api._render_lock.release()
    assert list(temp_root.iterdir())==[]


def test_disconnected_response_cleans_preview(tmp_path):
    temporary=tempfile.TemporaryDirectory(dir=tmp_path)
    path=Path(temporary.name)/'preview.wav';path.write_bytes(b'synthetic')
    response=vst3_api.TemporaryWaveResponse(path,temporary,headers={})
    async def receive(): return {'type':'http.disconnect'}
    async def send(_message): raise RuntimeError('synthetic disconnect')
    with pytest.raises(RuntimeError, match='disconnect'):
        asyncio.run(response({'type':'http','method':'GET','headers':[]},receive,send))
    assert not path.exists()
