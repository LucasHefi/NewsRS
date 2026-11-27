from previous_schema import remove_alert_history_schema

from uuid import uuid4
import sqlite3

import pytest

from test_vst3_preview import prepared


def test_render_creates_unapproved_copy_and_tracks_source_approval(prepared, tmp_path):
    local, setup, original, data, temp_root, _, _ = prepared
    request = {**data, 'request_id': str(uuid4())}
    result = local.post('/api/v1/vst3/render', json=request)
    assert result.status_code == 200, result.text
    saved = result.json(); copied = saved['artifact_id']
    assert copied != original and saved['status'] == 'draft'
    assert saved['source_artifact_id'] == original and saved['source_decision_sequence'] == 1
    assert saved['class_id'] == 'A' * 32
    folder = tmp_path / 'music-artifacts'
    assert (folder / (copied + '.wav')).read_bytes() == (folder / (original + '.wav')).read_bytes()
    assert list(temp_root.iterdir()) == [] and not list(folder.glob('.vst3-*.tmp'))
    tracks = {item['id']: item for item in setup.get('/api/v1/tracks').json()}
    assert tracks[copied]['status'] == 'draft'
    assert tracks[copied]['requested_duration_seconds'] is None
    assert tracks[copied]['vst3_derivation']['source_artifact_id'] == original
    assert tracks[copied]['source_current'] and tracks[copied]['lyric_current']
    assert setup.get('/api/v1/playlist').json()['entries'] == []
    assert setup.post('/api/v1/playlist/entries',json={'artifact_id':copied,'expected_revision':0}).status_code == 409
    assert setup.post(f'/api/v1/tracks/{copied}/decisions',json={'decision':'approved','expected_sequence':0}).status_code == 201
    entry=setup.post('/api/v1/playlist/entries',json={'artifact_id':copied,'expected_revision':0})
    assert entry.status_code == 201
    entry_id=entry.json()['entries'][0]['id']
    assert setup.get(f'/api/v1/playlist/entries/{entry_id}/audio').status_code == 200
    assert local.get('/api/v1/vst3/render/'+request['request_id']).json()['status'] == 'approved'
    assert local.post('/api/v1/vst3/render',json=request).json()['artifact_id'] == copied
    assert local.post('/api/v1/vst3/render',json={**request,'class_id':'b'*32}).status_code == 409
    assert setup.post(f'/api/v1/tracks/{original}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code == 201
    assert not next(item for item in setup.get('/api/v1/tracks').json() if item['id']==copied)['source_current']
    assert setup.get(f'/api/v1/playlist/entries/{entry_id}/audio').status_code == 409
    assert setup.post(f'/api/v1/tracks/{copied}/decisions',json={'decision':'approved','expected_sequence':1}).status_code == 409
    assert setup.post(f'/api/v1/tracks/{original}/decisions',json={'decision':'approved','expected_sequence':2}).status_code == 201
    assert setup.get(f'/api/v1/playlist/entries/{entry_id}/audio').status_code == 409


def test_failed_publication_keeps_recoverable_copy_and_does_not_add_track(prepared, tmp_path, monkeypatch):
    local, setup, original, data, temp_root, _, _ = prepared
    from newsrs import vst3_api
    original_link = vst3_api.os.link
    monkeypatch.setattr(vst3_api.os, 'link', lambda *_a, **_kw: (_ for _ in ()).throw(OSError('simulated failure')))
    request_id=str(uuid4())
    response = local.post('/api/v1/vst3/render',json={**data,'request_id':request_id})
    assert response.status_code == 409
    assert [item['id'] for item in setup.get('/api/v1/tracks').json()] == [original]
    assert list(temp_root.iterdir()) == []
    assert local.get('/api/v1/vst3/render/'+request_id).json()['file_state']=='candidate'
    monkeypatch.setattr(vst3_api.os,'link',original_link)
    restored=local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True})
    assert restored.status_code==200 and restored.json()['state']=='saved'
    assert not list((tmp_path/'music-artifacts').glob('.vst3-*.tmp'))
    copy=next(item for item in setup.get('/api/v1/tracks').json() if item['id'] != original)
    assert copy['status']=='draft' and copy['vst3_derivation']['recovered'] is True


def test_processing_a_copy_requires_its_own_approval(prepared):
    local, setup, original, data, _, _, _ = prepared
    first = local.post('/api/v1/vst3/render',json={**data,'request_id':str(uuid4())}).json()
    copied = first['artifact_id']
    assert local.post('/api/v1/vst3/render',json={**data,'artifact_id':copied,'request_id':str(uuid4())}).status_code == 409
    assert setup.post(f'/api/v1/tracks/{copied}/decisions',json={'decision':'approved','expected_sequence':0}).status_code == 201
    attempt = local.post('/api/v1/vst3/render',json={**data,'artifact_id':copied,'request_id':str(uuid4())})
    assert attempt.status_code == 200 and attempt.json()['status'] == 'draft'


def test_backup_restores_derivative_and_source_links(prepared, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from newsrs.backup_bundle import create_backup, restore_backup
    from newsrs.main import app
    local, setup, original, data, _, _, _ = prepared
    copied = local.post('/api/v1/vst3/render',json={**data,'request_id':str(uuid4())}).json()['artifact_id']
    archive=tmp_path/'backup.zip'; create_backup(tmp_path, archive)
    restored=tmp_path/'restored'; restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    client=TestClient(app)
    tracks={item['id']:item for item in client.get('/api/v1/tracks').json()}
    assert tracks[copied]['status']=='draft' and tracks[copied]['vst3_derivation']['source_artifact_id']==original
    assert tracks[copied]['source_current']
    assert client.post(f'/api/v1/tracks/{copied}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
    assert client.post(f'/api/v1/tracks/{original}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code==201
    assert not next(item for item in client.get('/api/v1/tracks').json() if item['id']==copied)['source_current']


def test_revocation_after_processing_before_publication_leaves_no_copy(prepared, tmp_path, monkeypatch):
    from newsrs import vst3_api
    local, setup, original, data, temp_root, _, _ = prepared
    actual_preview=vst3_api._preview
    def changed(*args, **kwargs):
        result=actual_preview(*args, **kwargs)
        assert setup.post(f'/api/v1/tracks/{original}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code==201
        return result
    monkeypatch.setattr(vst3_api,'_preview',changed)
    request_id=str(uuid4())
    assert local.post('/api/v1/vst3/render',json={**data,'request_id':request_id}).status_code==409
    assert list(temp_root.iterdir())==[]
    assert [item['id'] for item in setup.get('/api/v1/tracks').json()]==[original]
    assert local.get('/api/v1/vst3/render/'+request_id).status_code==404
    assert sorted(path.name for path in (tmp_path/'music-artifacts').iterdir())==[original+'.wav']


def test_source_change_at_publication_removes_uncommitted_copy(prepared, tmp_path, monkeypatch):
    from newsrs import vst3_api
    local, setup, original, data, temp_root, _, _ = prepared
    actual_link=vst3_api.os.link
    def link_then_change(*args, **kwargs):
        actual_link(*args, **kwargs)
        with (tmp_path/'music-artifacts'/f'{original}.wav').open('ab') as output:
            output.write(b'x')
    monkeypatch.setattr(vst3_api.os, 'link', link_then_change)
    request_id=str(uuid4())
    assert local.post('/api/v1/vst3/render',json={**data,'request_id':request_id}).status_code==409
    assert list(temp_root.iterdir())==[]
    assert [item['id'] for item in setup.get('/api/v1/tracks').json()]==[original]
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/recover',json={'confirmed':True}).status_code==409
    assert local.post(f'/api/v1/vst3/recovery/{request_id}/discard',json={'confirmed':True}).json()['state']=='discarded'
    assert sorted(path.name for path in (tmp_path/'music-artifacts').iterdir())==[original+'.wav']


def test_identifier_collision_never_overwrites_original(prepared, tmp_path, monkeypatch):
    from uuid import UUID
    from newsrs import vst3_api
    local, setup, original, data, temp_root, _, _ = prepared
    source = tmp_path/'music-artifacts'/f'{original}.wav'
    before = source.read_bytes()
    monkeypatch.setattr(vst3_api,'uuid4',lambda: UUID(original))
    assert local.post('/api/v1/vst3/render',json={**data,'request_id':str(uuid4())}).status_code == 409
    assert source.read_bytes()==before and list(temp_root.iterdir())==[]
    assert [item['id'] for item in setup.get('/api/v1/tracks').json()]==[original]


def test_backup_rejects_incorrect_derivation(prepared, tmp_path):
    from newsrs.backup_bundle import BackupError, create_backup
    local, _, _, data, _, _, _ = prepared
    copied = local.post('/api/v1/vst3/render',json={**data,'request_id':str(uuid4())}).json()['artifact_id']
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('UPDATE vst3_derivations SET source_sha256=? WHERE artifact_id=?',('0'*64,copied))
    with pytest.raises(BackupError,match='Původ VST3 kopie'):
        create_backup(tmp_path,tmp_path/'invalid.zip')
    assert not (tmp_path/'invalid.zip').exists()


def test_restore_and_upgrade_from_previous_schema(prepared, tmp_path):
    from newsrs.backup_bundle import SCHEMA, create_backup, restore_backup
    from newsrs.migrate import upgrade_database
    _, _, original, _, _, _, _ = prepared
    database=tmp_path/'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('ALTER TABLE generation_jobs DROP COLUMN prevent_early_end')
        remove_alert_history_schema(db)
        db.execute('DROP TABLE alert_thresholds')
        db.execute('DROP TABLE access_events')
        db.execute('DROP TABLE playlist_agent_events')
        db.execute('DROP TABLE article_agent_decisions')
        db.execute('DROP TABLE article_auto_selections')
        db.execute('DROP TABLE feed_selection_rules')
        db.execute('DROP TABLE vst3_parameter_settings')
        db.execute('DROP TABLE visual_scene_text_layers')
        db.execute('DROP TABLE vst3_publications')
        db.execute('DROP TABLE vst3_derivations')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0030_playlist_autofill'")
    archive=tmp_path/'old.zip'; create_backup(tmp_path,archive,source_schema='0030_playlist_autofill')
    restored=tmp_path/'restored'; restore_backup(archive,restored)
    upgrade_database(database)
    for path in (database,restored/'newsrs.sqlite3'):
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()==(SCHEMA,)
            assert db.execute('SELECT count(*) FROM vst3_derivations').fetchone()==(0,)
            assert db.execute('SELECT id FROM music_artifacts').fetchone()==(original,)
