from pathlib import Path
import shutil
import sqlite3
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest

from newsrs import migrate, vst3_api
from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.db import create_sqlite_engine
from test_vst3_preview import prepared


def create_copy(local, source, base, index):
    request = {**base, 'artifact_id': source, 'expected_decision_sequence': 1,
               'request_id': str(uuid4()), 'class_id': str(index) * 32}
    response = local.post('/api/v1/vst3/render', json=request)
    assert response.status_code == 200, response.text
    return response.json()['artifact_id'], request


def approve(setup, artifact):
    response = setup.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0})
    assert response.status_code == 201, response.text


def test_four_stage_chain_approval_limit_provenance_and_backup(prepared, tmp_path, monkeypatch):
    local, setup, original, base, _, _, _ = prepared
    copies = []; source = original
    for index in range(1, 5):
        source, request = create_copy(local, source, base, index)
        copies.append(source)
        assert local.post('/api/v1/vst3/render', json=request).json()['artifact_id'] == source
        approve(setup, source)
    tracks = {t['id']: t for t in setup.get('/api/v1/tracks').json()}
    document = setup.get('/api/v1/lyrics').json()[0]['id']
    related = {t['id'] for t in setup.get('/api/v1/tracks', params={'lyric_document_id': document}).json()}
    assert related == {original, *copies}
    last = tracks[copies[-1]]
    assert last['source_current'] and last['status'] == 'approved'
    assert [step['artifact_id'] for step in last['vst3_chain']] == copies
    assert [step['source_artifact_id'] for step in last['vst3_chain']] == [original, *copies[:-1]]
    assert [step['class_id'] for step in last['vst3_chain']] == [str(i) * 32 for i in range(1, 5)]
    payload = {**base, 'artifact_id': copies[-1], 'expected_decision_sequence': 1}
    assert local.post('/api/v1/vst3/preview', json=payload).status_code == 409
    assert local.post('/api/v1/vst3/render', json={**payload, 'request_id': str(uuid4())}).status_code == 409
    entry = setup.post('/api/v1/playlist/entries', json={'artifact_id': copies[-1], 'expected_revision': 0}).json()['entries'][0]['id']
    audio = f'/api/v1/playlist/entries/{entry}/audio'
    assert setup.get(audio).status_code == 200
    archive = tmp_path / 'chain.zip'; create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'; restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    restored_track = next(t for t in setup.get('/api/v1/tracks').json() if t['id'] == copies[-1])
    assert restored_track['vst3_chain'] == last['vst3_chain']
    assert setup.get(audio).status_code == 200
    assert setup.post(f'/api/v1/tracks/{copies[1]}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
    assert setup.get(audio).status_code == 409
    invalid = {t['id']: t for t in setup.get('/api/v1/tracks').json()}
    assert invalid[copies[0]]['source_current'] is True
    assert invalid[copies[2]]['source_current'] is False and invalid[copies[3]]['source_current'] is False
    assert [step['artifact_id'] for step in invalid[copies[3]]['vst3_chain']] == copies
    assert setup.post(f'/api/v1/tracks/{copies[1]}/decisions', json={'decision': 'approved', 'expected_sequence': 2}).status_code == 201
    assert setup.get(audio).status_code == 409  # old source approval cannot silently become current again


def test_root_revocation_during_next_render_discards_everything(prepared, monkeypatch):
    local, setup, original, base, temp_root, _, _ = prepared
    first, _ = create_copy(local, original, base, 1); approve(setup, first)
    def revoke(source, target, **kwargs):
        shutil.copyfile(source, target)
        assert setup.post(f'/api/v1/tracks/{original}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
        return {'clipped_samples': 0, 'latency_samples': 0}
    monkeypatch.setattr(vst3_api, 'render_wav', revoke)
    request = {**base, 'artifact_id': first, 'expected_decision_sequence': 1, 'request_id': str(uuid4())}
    assert local.post('/api/v1/vst3/render', json=request).status_code == 409
    assert local.get('/api/v1/vst3/render/' + request['request_id']).status_code == 404
    assert list(temp_root.iterdir()) == []
    assert len(setup.get('/api/v1/tracks').json()) == 2


def test_downgrade_and_backup_refuse_cyclic_chain(prepared, tmp_path):
    local, setup, original, base, _, _, _ = prepared
    first, _ = create_copy(local, original, base, 1); approve(setup, first)
    second, _ = create_copy(local, first, base, 2); approve(setup, second)
    path = tmp_path / 'newsrs.sqlite3'; engine = create_sqlite_engine(path)
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    try:
        with pytest.raises(RuntimeError, match='chained'):
            with engine.begin() as connection:
                connection.exec_driver_sql('BEGIN IMMEDIATE'); config.attributes['connection'] = connection
                command.downgrade(config, '0038_agent_decisions')
        with sqlite3.connect(path) as db:
            db.execute('UPDATE vst3_derivations SET source_artifact_id=? WHERE artifact_id=?', (second, first))
        assert not next(t for t in setup.get('/api/v1/tracks').json() if t['id'] == second)['source_current']
        with pytest.raises(BackupError, match='cyklus'):
            create_backup(tmp_path, tmp_path / 'cycle.zip')
    finally:
        engine.dispose()


def test_chained_publication_survives_crash_and_checks_ancestor(prepared, tmp_path):
    from test_vst3_publication_recovery import crash_save
    local, setup, original, base, _, _, _ = prepared
    first, _ = create_copy(local, original, base, 1); approve(setup, first)
    request = {**base, 'artifact_id': first, 'expected_decision_sequence': 1, 'request_id': str(uuid4())}
    crash_save(tmp_path, request, 'after_link')
    assert local.get('/api/v1/vst3/render/' + request['request_id']).json()['state'] == 'pending'
    # A backup contains the pending record but not staging audio; it must be valid.
    create_backup(tmp_path, tmp_path / 'pending.zip')
    recovered = local.post('/api/v1/vst3/recovery/' + request['request_id'] + '/recover', json={'confirmed': True})
    assert recovered.status_code == 200, recovered.text
    second = recovered.json()['artifact_id']
    assert [s['artifact_id'] for s in next(t for t in setup.get('/api/v1/tracks').json() if t['id'] == second)['vst3_chain']] == [first, second]
    approve(setup, second)
    another = {**base, 'artifact_id': second, 'expected_decision_sequence': 1, 'request_id': str(uuid4())}
    crash_save(tmp_path, another, 'after_link')
    assert setup.post(f'/api/v1/tracks/{original}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
    assert local.post('/api/v1/vst3/recovery/' + another['request_id'] + '/recover', json={'confirmed': True}).status_code == 409
    assert local.post('/api/v1/vst3/recovery/' + another['request_id'] + '/discard', json={'confirmed': True}).json()['state'] == 'discarded'


def test_previous_backup_restores_single_effect_with_no_invented_steps(prepared, tmp_path, monkeypatch):
    local, setup, original, base, _, _, _ = prepared
    first, _ = create_copy(local, original, base, 1); approve(setup, first)
    path = tmp_path / 'newsrs.sqlite3'; engine = create_sqlite_engine(path)
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE'); config.attributes['connection'] = connection
            command.downgrade(config, '0038_agent_decisions')
        archive = tmp_path / 'previous.zip'; create_backup(tmp_path, archive, source_schema='0038_agent_decisions')
        restored = tmp_path / 'previous-restored'; restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        restored_track = next(t for t in setup.get('/api/v1/tracks').json() if t['id'] == first)
        assert restored_track['source_current'] and len(restored_track['vst3_chain']) == 1
        assert restored_track['vst3_chain'][0]['source_artifact_id'] == original
        second, _ = create_copy(local, first, base, 2)
        assert len(next(t for t in setup.get('/api/v1/tracks').json() if t['id'] == second)['vst3_chain']) == 2
    finally:
        engine.dispose()


def test_agent_review_reports_clipping_and_unverifiable_ancestry(prepared, tmp_path, monkeypatch):
    from test_agent_audio_api import auth, client
    local, setup, original, base, _, _, _ = prepared
    counts = iter([0, 30, 0])
    def render(source, target, **_kwargs):
        shutil.copyfile(source, target)
        return {'clipped_samples': next(counts), 'latency_samples': 0}
    monkeypatch.setattr(vst3_api, 'render_wav', render)
    source = original
    for index in range(1, 4):
        source, _ = create_copy(local, source, base, index)
        if index < 3:
            approve(setup, source)
    token = 'r' * 43
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_TOKEN', token)
    agent = client()
    url = f'/api/v1/tracks/{source}/decision-context'
    assert agent.get(url).status_code == 401
    response = agent.get(url, headers=auth(token))
    assert response.status_code == 200
    assert response.json()['vst3_clipped_samples'] == [0, 30, 0]
    assert response.json()['source_current'] is True
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as database:
        database.execute('UPDATE vst3_derivations SET source_sha256=? WHERE artifact_id=?', ('0' * 64, source))
    response = agent.get(url, headers=auth(token))
    assert response.status_code == 200
    assert response.json()['vst3_clipped_samples'] is None
    assert response.json()['source_current'] is False


def test_playlist_checks_each_vst3_chain_when_lyrics_are_shared(prepared):
    local, setup, original, base, *_ = prepared
    first, _ = create_copy(local, original, base, 1); approve(setup, first)
    second, _ = create_copy(local, first, base, 2); approve(setup, second)
    for revision, artifact in enumerate((first, second)):
        response = setup.post('/api/v1/playlist/entries', json={'artifact_id':artifact,'expected_revision':revision})
        assert response.status_code == 201, response.text
    assert setup.post(f'/api/v1/tracks/{first}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
    response = setup.get('/api/v1/playlist')
    assert response.status_code == 200
    first_entry, second_entry = response.json()['entries']
    assert first_entry['artifact_id'] == first and first_entry['source_current'] and not first_entry['approved']
    assert second_entry['artifact_id'] == second and not second_entry['source_current'] and second_entry['approved']
    # Reapproval cannot revive the old derivation: it references the previous
    # approval sequence even though the parent is approved again.
    assert setup.post(f'/api/v1/tracks/{first}/decisions',json={'decision':'approved','expected_sequence':2}).status_code == 201
    first_entry,second_entry=setup.get('/api/v1/playlist').json()['entries']
    assert first_entry['approved'] and first_entry['source_current']
    assert second_entry['approved'] and not second_entry['source_current']
    # Both copies share the original, so revoking it invalidates each chain.
    assert setup.post(f'/api/v1/tracks/{original}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code == 201
    first_entry,second_entry=setup.get('/api/v1/playlist').json()['entries']
    assert not first_entry['source_current'] and not second_entry['source_current']
