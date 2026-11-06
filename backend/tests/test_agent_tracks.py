from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import sys
import sqlite3

from fastapi.testclient import TestClient
import pytest

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue
from test_playlist import make_track

READ = 'k' * 43
AUDIO = 'm' * 43
WRITE = 'v' * 43
OTHER = 'x' * 43


def setup(tmp_path, monkeypatch):
    path, engine, queue, spec, ordinary, feed, article, xml, lyric = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'agent-review')
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_TRACK_AUDIO_TOKEN', AUDIO)
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_WRITE_TOKEN', WRITE)
    return path, engine, queue, ordinary, client(), track, feed, article


def test_agent_track_list_scope_filters_and_pagination(tmp_path, monkeypatch):
    path, engine, queue, spec, ordinary, feed, article, xml, lyric = fixture_queue(tmp_path, monkeypatch)
    draft = make_track(tmp_path, queue, spec, 'older-draft')
    approved = make_track(tmp_path, queue, spec, 'newer-approved')
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_TRACK_AUDIO_TOKEN', AUDIO)
    api = client()
    try:
        assert ordinary.post(f'/api/v1/tracks/{approved}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
        assert api.get('/api/v1/tracks').status_code == 401
        assert api.get('/api/v1/tracks', headers=auth(AUDIO)).status_code == 403
        response = api.get('/api/v1/tracks', headers=auth(READ), params={'status':'approved','limit':1})
        assert response.status_code == 200 and response.headers['cache-control'] == 'private, no-store'
        item = response.json()[0]
        assert item['id'] == approved and item['status'] == 'approved' and item['decision_sequence'] == 1
        assert item['file_present'] and item['source_current'] and item['lyric_current']
        assert 'vst3_chain' not in item and 'sha256' not in item
        assert api.get('/api/v1/tracks', headers=auth(READ), params={'status':'draft','limit':1}).json()[0]['id'] == draft
        assert api.get('/api/v1/tracks', headers=auth(READ), params={'q':item['title'].upper(),'status':'approved'}).json()[0]['id'] == approved
        assert api.get('/api/v1/tracks', headers=auth(READ), params={'offset':2}).json() == []
        assert api.get('/api/v1/tracks', headers=auth(READ), params={'lyric_document_id':'bad'}).status_code == 422
    finally:
        engine.dispose()


def test_track_agent_scope_audio_review_and_approval(tmp_path, monkeypatch):
    path, engine, queue, ordinary, api, track, feed, article = setup(tmp_path, monkeypatch)
    url=f'/api/v1/tracks/{track}'
    context=api.get(url+'/decision-context',headers=auth(READ))
    assert context.status_code==200 and context.headers['cache-control']=='private, no-store'
    value=context.json(); raw=(tmp_path/'music-artifacts'/f'{track}.wav').read_bytes()
    assert value=={'artifact_id':track,'sha256':hashlib.sha256(raw).hexdigest(),'size_bytes':len(raw),
                   'status':'draft','sequence':0,'source_current':True,'lyric_current':True,'file_present':True,'vst3_clipped_samples':[]}
    assert api.get(url+'/decision-context',headers=auth(AUDIO)).status_code==403
    assert api.get(url+'/audio',headers=auth(READ)).status_code==403
    assert api.get(url+'/audio').status_code==401
    assert api.get(url+'/audio',headers={**auth(AUDIO),'Origin':'http://localhost'}).status_code==403
    assert api.get(url+'/audio',headers={**auth(AUDIO),'Range':'bytes=0-9'}).content==raw[:10]
    assert api.head(url+'/audio',headers=auth(AUDIO)).status_code==200
    body={'decision':'approved','expected_sequence':0,'expected_sha256':value['sha256']}
    assert api.post(url+'/decision',headers=auth(READ),json=body).status_code==403
    assert api.post(url+'/decision',headers=auth(AUDIO),json=body).status_code==403
    assert api.post(url+'/decision',headers=auth(WRITE),json={**body,'expected_sha256':'0'*64}).status_code==409
    assert api.post(url+'/decision',headers=auth(WRITE),json={**body,'expected_sequence':True}).status_code==422
    result=api.post(url+'/decision',headers=auth(WRITE),json=body)
    assert result.status_code==200 and result.json()=={'artifact_id':track,'sequence':1,'decision':'approved','playlist_result':'disabled'}
    assert api.post(url+'/decision',headers=auth(WRITE),json=body).status_code==409
    assert ordinary.get('/api/v1/tracks').json()[0]['decision_origin']=='agent'
    assert ordinary.get(url+'/decisions').json()[0]['origin']=='agent'
    assert any(e['action']=='agent_approved' for e in ordinary.get('/api/v1/activity?category=music').json()['events'])
    assert ordinary.post(url+'/decisions',json={'decision':'rejected','expected_sequence':1}).status_code==201
    assert ordinary.get('/api/v1/tracks').json()[0]['decision_origin']=='unknown'
    assert [x['origin'] for x in ordinary.get(url+'/decisions').json()]==['unknown','agent']
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_WRITE_TOKEN',AUDIO)
    assert api.get(url+'/decision-context',headers=auth(READ)).status_code==503
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_WRITE_TOKEN',WRITE)
    archive=tmp_path/'saved.zip';create_backup(tmp_path,archive)
    restored=tmp_path/'restored';restore_backup(archive,restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert [x['origin'] for x in ordinary.get(url+'/decisions').json()]==['unknown','agent']
    engine.dispose()


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX permissions and symlinks')
def test_agent_context_and_list_agree_on_unsafe_and_missing_audio(tmp_path, monkeypatch):
    _, engine, _, ordinary, api, track, _, _ = setup(tmp_path, monkeypatch)
    folder = tmp_path / 'music-artifacts'; file = folder / f'{track}.wav'
    url = f'/api/v1/tracks/{track}/decision-context'
    def check(expected):
        assert api.get(url, headers=auth(READ)).json()['file_present'] is expected
        assert api.get('/api/v1/tracks', headers=auth(READ)).json()[0]['file_present'] is expected
        assert ordinary.get('/api/v1/tracks').json()[0]['file_present'] is expected
    try:
        check(True)
        folder.chmod(0o755)
        check(False)
        folder.chmod(0o700)
        relocated = tmp_path / 'relocated'; folder.rename(relocated); folder.symlink_to(relocated, target_is_directory=True)
        check(False)
        folder.unlink(); relocated.rename(folder)
        data = file.read_bytes(); file.write_bytes(data[:-1])
        check(False)
        file.write_bytes(data)
        check(True)
        file.unlink(); check(False)
    finally:
        if folder.is_symlink(): folder.unlink(); (tmp_path / 'relocated').rename(folder)
        folder.chmod(0o700)
        engine.dispose()


def test_agent_approval_uses_rules_and_rolls_back_atomically(tmp_path, monkeypatch):
    path, engine, queue, ordinary, api, track, feed, article = setup(tmp_path, monkeypatch)
    assert ordinary.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':False,'auto_add_approved':True,'expected_revision':0}).status_code==200
    url=f'/api/v1/tracks/{track}'
    context=api.get(url+'/decision-context',headers=auth(READ)).json()
    body={'decision':'approved','expected_sequence':0,'expected_sha256':context['sha256']}
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER fail_track_agent BEFORE INSERT ON track_agent_decisions BEGIN SELECT RAISE(ABORT,'fail'); END")
    failing=TestClient(api.app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234),raise_server_exceptions=False)
    assert failing.post(url+'/decision',headers=auth(WRITE),json=body).status_code==500
    assert ordinary.get(url+'/decisions').json()==[] and ordinary.get('/api/v1/playlist').json()['entries']==[]
    with sqlite3.connect(path) as db:db.execute('DROP TRIGGER fail_track_agent')
    def decide(_):return api.post(url+'/decision',headers=auth(WRITE),json=body)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(decide,range(2)))
    assert sorted(r.status_code for r in results)==[200,409]
    assert next(r for r in results if r.status_code==200).json()['playlist_result']=='added'
    assert ordinary.get('/api/v1/playlist').json()['entries'][0]['artifact_id']==track
    engine.dispose()


def test_agent_approval_rechecks_audio_and_source(tmp_path, monkeypatch):
    path, engine, queue, ordinary, api, track, feed, article=setup(tmp_path,monkeypatch)
    url=f'/api/v1/tracks/{track}'
    value=api.get(url+'/decision-context',headers=auth(READ)).json()
    body={'decision':'approved','expected_sequence':0,'expected_sha256':value['sha256']}
    audio=tmp_path/'music-artifacts'/f'{track}.wav';raw=audio.read_bytes();audio.write_bytes(raw[:-1]+b'\x02')
    assert api.get(url+'/audio',headers=auth(AUDIO)).status_code==409
    assert api.post(url+'/decision',headers=auth(WRITE),json=body).status_code==409
    audio.write_bytes(raw)
    assert ordinary.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'rejected'}).status_code==200
    assert api.post(url+'/decision',headers=auth(WRITE),json=body).status_code==409
    assert ordinary.get(url+'/decisions').json()==[]
    engine.dispose()


def test_track_provenance_migration_and_backup_validation(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from newsrs import migrate
    path, engine, queue, ordinary, api, track, feed, article=setup(tmp_path,monkeypatch)
    config=Config();config.set_main_option('script_location',str(Path(migrate.__file__).parent/'migrations'))
    def downgrade():
        with engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE');config.attributes['connection']=connection
            command.downgrade(config,'0046_agent_job_events')
    downgrade()
    old=tmp_path/'old.zip';create_backup(tmp_path,old,source_schema='0046_agent_job_events')
    restore_backup(old,tmp_path/'old-restored')
    migrate.upgrade_database(path)
    url=f'/api/v1/tracks/{track}';value=api.get(url+'/decision-context',headers=auth(READ)).json()
    assert api.post(url+'/decision',headers=auth(WRITE),json={'decision':'rejected','expected_sequence':0,'expected_sha256':value['sha256']}).status_code==200
    with pytest.raises(RuntimeError,match='provenance'):downgrade()
    with sqlite3.connect(path) as db:
        db.execute('PRAGMA ignore_check_constraints=ON')
        db.execute("UPDATE track_decisions SET decision='invalid'")
    with pytest.raises((BackupError, RuntimeError)):create_backup(tmp_path,tmp_path/'invalid.zip')
    engine.dispose()
