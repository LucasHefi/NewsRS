"""Independent model consent, queue routing and retry for the ACE-Step path."""
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4
import zipfile
import os
import pytest

from fastapi.testclient import TestClient

from newsrs import acestep_catalog, acestep_settings, acestep_worker, music_daemon, music_watch, music_watch_ace, vst3_flatpak
from newsrs.main import app
from newsrs.yue_worker import WorkerError
from newsrs.backup_bundle import create_backup, restore_backup
from test_job_queue import fixture_queue


def setup_ace(tmp_path, monkeypatch):
    database, engine, queue, spec, _client, _feed, _article, _xml, lyric = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    runtime = acestep_worker.AceRuntime(tmp_path/'operator-runtime')
    monkeypatch.setattr(acestep_catalog, 'selected_runtime', lambda:runtime)
    monkeypatch.setattr(acestep_worker, 'verified_files', lambda _runtime:nullcontext())
    client = TestClient(app, client=('127.0.0.1', 1234))
    payload = {'request_key':str(uuid4()),'lyric_document_id':lyric['id'],'lyric_revision_id':lyric['current']['id'],
               'style':'fiktivní','duration_seconds':10,'steps':8,'seed':42,'model':acestep_worker.MODEL_ID}
    return database, engine, queue, client, payload, runtime


def test_independent_consent_queue_and_retry(tmp_path, monkeypatch):
    database, engine, queue, client, payload, runtime = setup_ace(tmp_path, monkeypatch)
    before = client.get('/api/v1/music/runtime').json()
    assert before['acestep']['detected'] and not before['acestep']['license_acknowledged']
    assert client.post('/api/v1/music/jobs',json=payload).status_code == 409
    assert client.post('/api/v1/music/acestep/acknowledgment',json={'acknowledge':False}).status_code == 422
    assert client.post('/api/v1/music/acestep/acknowledgment',json={'acknowledge':True}).status_code == 200
    assert client.post('/api/v1/music/acestep/acknowledgment',json={'acknowledge':True}).status_code == 200
    status = client.get('/api/v1/music/runtime').json()
    assert status['acestep']['license_acknowledged'] and not status['license_acknowledged']
    assert client.post('/api/v1/music/jobs',json={**payload,'prevent_early_end':True}).status_code == 422
    result = client.post('/api/v1/music/jobs',json=payload)
    assert result.status_code == 200 and result.json()['worker_mode'] == 'external'
    job_id = result.json()['job_id']
    assert client.get('/api/v1/music/jobs/next').json()['job']['engine'] == 'acestep'
    assert music_watch.pending(database)
    lease = queue.claim(engine='acestep',model=acestep_worker.MODEL_ID)
    assert lease.job.id == job_id
    queue.fail(job_id,lease.token,'worker_error')
    retry = client.post(f'/api/v1/music/jobs/{job_id}/retry',json={'request_key':str(uuid4())})
    assert retry.status_code == 200
    child = queue.get(retry.json()['job_id'])
    assert child.retry_of_job_id == job_id and child.engine == 'acestep' and child.model == runtime.model_id
    engine.dispose();client.close()


def test_consent_requires_local_unforwarded_request(tmp_path, monkeypatch):
    _database, engine, _queue, client, _payload, _runtime = setup_ace(tmp_path, monkeypatch)
    forwarded = client.post('/api/v1/music/acestep/acknowledgment',json={'acknowledge':True},headers={'X-Forwarded-For':'192.0.2.1'})
    assert forwarded.status_code == 403
    remote = TestClient(app,client=('192.0.2.1',1234))
    assert remote.post('/api/v1/music/acestep/acknowledgment',json={'acknowledge':True}).status_code == 403
    assert not client.get('/api/v1/music/runtime').json()['acestep']['license_acknowledged']
    remote.close();client.close();engine.dispose()


def test_failed_verification_never_queues_and_daemon_routes_ace(tmp_path, monkeypatch):
    database, engine, queue, client, payload, runtime = setup_ace(tmp_path, monkeypatch)
    client.post('/api/v1/music/acestep/acknowledgment',json={'acknowledge':True})
    def fail(_runtime): raise WorkerError('incorrect files')
    monkeypatch.setattr(acestep_worker,'verified_files',fail)
    assert client.post('/api/v1/music/jobs',json=payload).status_code == 409
    assert client.get('/api/v1/music/jobs').json() == []
    monkeypatch.setattr(acestep_worker,'verified_files',lambda _runtime:nullcontext())
    response = client.post('/api/v1/music/jobs',json=payload)
    assert response.status_code == 200
    seen = []
    def run(_queue, chosen, root, **kwargs):
        seen.append((chosen,root,kwargs['worker_lock_fd']))
        return SimpleNamespace(status='succeeded')
    monkeypatch.setattr(music_daemon,'run_one',run)
    assert music_daemon.main() == 0 and seen[0][0] == runtime and seen[0][1] == tmp_path
    engine.dispose();client.close()


def test_runtime_preflight_requires_explicit_absolute_complete_environment(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    assert acestep_catalog.selected_runtime() is None
    monkeypatch.setenv('NEWSRS_ACESTEP_ROOT','relative')
    assert acestep_catalog.selected_runtime() is None
    root = tmp_path/'ace'; (root/'.git').mkdir(parents=True); (root/'.venv/bin').mkdir(parents=True)
    (root/'.venv/bin/python').write_bytes(b'not a real interpreter')
    monkeypatch.setenv('NEWSRS_ACESTEP_ROOT',str(root))
    assert acestep_catalog.selected_runtime() is None
    for name in acestep_worker.WEIGHTS:
        path = root/'checkpoints'/name;path.parent.mkdir(parents=True,exist_ok=True);path.touch()
    assert acestep_catalog.selected_runtime().root == root
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT')
    assert acestep_catalog.selected_runtime() is None
    _path, token = acestep_settings.save(str(root),None)
    assert acestep_catalog.selected_runtime().root == root
    acestep_settings.save(None,token)
    assert acestep_catalog.selected_runtime() is None
    monkeypatch.setenv('NEWSRS_ACESTEP_ROOT',str(root))
    (root/'.git').rmdir();(root/'.git').write_text('gitdir: /elsewhere')
    assert acestep_catalog.selected_runtime() is None


def test_local_setting_verification_compare_and_safe_removal(tmp_path, monkeypatch):
    _database, engine, _queue, client, _payload, _runtime = setup_ace(tmp_path, monkeypatch)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    initial=client.get('/api/v1/music/acestep/settings').json()
    assert initial == {'source':'none','root':None,'token':None}
    path=str(tmp_path/'prepared-checkout')
    assert client.post('/api/v1/music/acestep/settings',json={'root':'relative','expected_token':None,'confirmed':True}).status_code == 409
    saved=client.post('/api/v1/music/acestep/settings',json={'root':path,'expected_token':None,'confirmed':True})
    assert saved.status_code == 200
    value=saved.json(); assert value['root']==path and value['source']=='saved'
    assert acestep_settings.read()==(path,value['token'])
    assert (tmp_path/acestep_settings.NAME).stat().st_mode & 0o077 == 0
    assert client.post('/api/v1/music/acestep/settings',json={'root':str(tmp_path/'other'),'expected_token':None,'confirmed':True}).status_code == 409
    assert client.post('/api/v1/music/acestep/settings',json={'root':None,'expected_token':value['token'],'confirmed':False}).status_code == 422
    removed=client.post('/api/v1/music/acestep/settings',json={'root':None,'expected_token':value['token'],'confirmed':True})
    assert removed.status_code == 200 and removed.json()['root'] is None
    assert removed.json()['token'] != value['token']
    assert path not in (tmp_path/acestep_settings.NAME).read_text()
    assert (tmp_path/'prepared-checkout').exists() is False
    engine.dispose();client.close()


def test_setting_rejects_symlink_and_environment_override(tmp_path,monkeypatch):
    _database, engine, _queue, client, _payload, _runtime = setup_ace(tmp_path, monkeypatch)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    sentinel=tmp_path/'untouched';sentinel.write_text('do not change')
    (tmp_path/acestep_settings.NAME).symlink_to(sentinel)
    assert client.get('/api/v1/music/acestep/settings').status_code == 409
    assert client.post('/api/v1/music/acestep/settings',json={'root':None,'expected_token':None,'confirmed':True}).status_code == 409
    assert sentinel.read_text()=='do not change'
    monkeypatch.setenv('NEWSRS_ACESTEP_ROOT',str(tmp_path/'from-environment'))
    assert client.get('/api/v1/music/acestep/settings').json()['source']=='environment'
    assert client.post('/api/v1/music/acestep/settings',json={'root':None,'expected_token':None,'confirmed':True}).status_code == 409
    engine.dispose();client.close()


def test_backup_preserves_model_confirmation_but_excludes_local_path(tmp_path,monkeypatch):
    _database, engine, _queue, client, _payload, _runtime = setup_ace(tmp_path,monkeypatch)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    path=str(tmp_path/'private-operator-checkout')
    configured=client.post('/api/v1/music/acestep/settings',json={'root':path,'expected_token':None,'confirmed':True})
    assert configured.status_code == 200
    assert client.post('/api/v1/music/acestep/acknowledgment',json={'acknowledge':True}).status_code == 200
    archive=tmp_path/'backup.zip';create_backup(tmp_path,archive)
    with zipfile.ZipFile(archive) as bundle:
        assert all(acestep_settings.NAME not in name for name in bundle.namelist())
        assert all(path.encode() not in bundle.read(name) for name in bundle.namelist())
    restored=tmp_path/'restored';restore_backup(archive,restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert acestep_settings.read()==(None,None)
    assert client.get('/api/v1/music/runtime').json()['acestep']['license_acknowledged']
    engine.dispose();client.close()


def test_unsupported_platform_fails_closed_without_accessing_local_settings(monkeypatch):
    monkeypatch.setattr(acestep_catalog.sys,'platform','win32')
    def forbidden(): raise AssertionError('Non-Linux preflight should not read local settings')
    monkeypatch.setattr(acestep_settings,'read',forbidden)
    assert acestep_catalog.selected_runtime() is None


def test_flatpak_uses_host_verifier_and_never_queues_on_failure(tmp_path,monkeypatch):
    _database, engine, queue, client, payload, _runtime = setup_ace(tmp_path,monkeypatch)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    monkeypatch.setattr(vst3_flatpak,'in_flatpak',lambda:True)
    seen=[];enabled={'value':False}
    def ask(root,operation,path,**_kwargs):
        seen.append((root,operation,path));return enabled['value']
    monkeypatch.setattr(music_watch_ace,'request',ask)
    target=str(tmp_path/'only-on-host')
    config={'root':target,'expected_token':None,'confirmed':True}
    assert client.post('/api/v1/music/acestep/settings',json=config).status_code == 409
    assert not (tmp_path/acestep_settings.NAME).exists()
    enabled['value']=True
    assert client.post('/api/v1/music/acestep/settings',json=config).status_code == 200
    assert client.get('/api/v1/music/runtime').json()['acestep']['detected']
    assert client.post('/api/v1/music/acestep/acknowledgment',json={'acknowledge':True}).status_code == 200
    enabled['value']=False
    assert client.post('/api/v1/music/jobs',json=payload).status_code == 409
    assert client.get('/api/v1/music/jobs').json()==[]
    enabled['value']=True
    response=client.post('/api/v1/music/jobs',json=payload)
    assert response.status_code == 200 and queue.get(response.json()['job_id']).engine == 'acestep'
    assert {operation for _root,operation,_path in seen} == {'verify_candidate','preflight','verify_current'}
    assert all(root==tmp_path and path==target for root,_operation,path in seen)
    engine.dispose();client.close()


def test_setting_version_rejects_aba_and_reads_legacy(tmp_path,monkeypatch):
    import json
    _database,engine,_queue,client,_payload,_runtime=setup_ace(tmp_path,monkeypatch)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    try:
        path=str(tmp_path/'prepared')
        legacy=tmp_path/acestep_settings.NAME
        legacy.write_text(json.dumps({'version':1,'root':path}));legacy.chmod(0o600)
        first=client.get('/api/v1/music/acestep/settings').json();assert first['root']==path
        removed=client.post('/api/v1/music/acestep/settings',json={'root':None,'expected_token':first['token'],'confirmed':True}).json()
        assert removed['source']=='none' and removed['token'] and removed['token']!=first['token']
        again=client.post('/api/v1/music/acestep/settings',json={'root':path,'expected_token':removed['token'],'confirmed':True}).json()
        assert again['root']==path and again['token'] not in (first['token'],removed['token'])
        stale=client.post('/api/v1/music/acestep/settings',json={'root':None,'expected_token':first['token'],'confirmed':True})
        assert stale.status_code==409 and client.get('/api/v1/music/acestep/settings').json()==again
        removed_again=client.post('/api/v1/music/acestep/settings',json={'root':None,'expected_token':again['token'],'confirmed':True}).json()
        assert removed_again['token']!=removed['token']
        assert client.post('/api/v1/music/acestep/settings',json={'root':path,'expected_token':None,'confirmed':True}).status_code==409
    finally:engine.dispose();client.close()


def test_once_setting_recovers_after_lost_response_without_overwriting_later_edit(tmp_path,monkeypatch):
    from uuid import uuid4
    from concurrent.futures import ThreadPoolExecutor
    _database,engine,_queue,client,_payload,_runtime=setup_ace(tmp_path,monkeypatch)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    try:
        request=str(uuid4());target=str(tmp_path/'runtime-a')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:acestep_settings.save(target,None,change_id=request),range(2)))
        assert results[0]==results[1] and results[0][0]==target
        token=results[0][1]
        with pytest.raises(acestep_settings.SettingsError):acestep_settings.save(str(tmp_path/'other'),None,change_id=request)
        with pytest.raises(acestep_settings.SettingsError):acestep_settings.save(target,'0'*64,change_id=request)
        changed=acestep_settings.save(str(tmp_path/'runtime-b'),token)
        with pytest.raises(acestep_settings.SettingsError):acestep_settings.save(target,None,change_id=request)
        assert acestep_settings.read()==changed
        removal=str(uuid4());removed=acestep_settings.save(None,changed[1],change_id=removal)
        assert removed==acestep_settings.save(None,changed[1],change_id=removal)
        assert acestep_settings.read()==removed
    finally:engine.dispose();client.close()


def test_once_setting_fsync_failure_recovers_only_matching_request(tmp_path,monkeypatch):
    from uuid import uuid4
    import stat
    _database,engine,_queue,client,_payload,_runtime=setup_ace(tmp_path,monkeypatch)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    original=acestep_settings.os.fsync;failed=[]
    def fail_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) and not failed:
            failed.append(True);raise OSError('synthetic interruption')
        return original(fd)
    monkeypatch.setattr(acestep_settings.os,'fsync',fail_directory)
    try:
        request=str(uuid4());target=str(tmp_path/'runtime')
        with pytest.raises(acestep_settings.SettingsError):acestep_settings.save(target,None,change_id=request)
        committed=acestep_settings.read();assert committed[0]==target
        assert acestep_settings.save(target,None,change_id=request)==committed
        with pytest.raises(acestep_settings.SettingsError):acestep_settings.save(target,None,change_id=str(uuid4()))
    finally:engine.dispose();client.close()
