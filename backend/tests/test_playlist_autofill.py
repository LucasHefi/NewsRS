from previous_schema import remove_alert_history_schema

from concurrent.futures import ThreadPoolExecutor
import sqlite3
from fastapi.testclient import TestClient
import pytest

from newsrs import backup_bundle, playlist
from newsrs.migrate import upgrade_database
from newsrs.main import app
from test_job_queue import fixture_queue
from test_playlist import make_track


def decision(client, artifact, value, sequence):
    return client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': value, 'expected_sequence': sequence})


def rules(client, revision, *, auto=True):
    return client.put('/api/v1/playlist/rules', json={'repeat': False, 'skip_invalid': False,
                      'auto_add_approved': auto, 'expected_revision': revision})


def test_opt_in_adds_only_new_approved_tracks_and_records_origin(tmp_path, monkeypatch):
    database, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        first, second = [make_track(tmp_path, queue, spec, name) for name in ('manual', 'automatic')]
        assert decision(client, first, 'approved', 0).json()['playlist_result'] == 'disabled'
        assert client.get('/api/v1/playlist').json()['entries'] == []
        assert rules(client, 0).json()['auto_add_approved'] is True
        with TestClient(app) as reopened:
            assert reopened.get('/api/v1/playlist/rules').json()['auto_add_approved'] is True
        # Enabling the rule does not retroactively add the already-approved track.
        assert client.get('/api/v1/playlist').json()['entries'] == []
        result = decision(client, second, 'approved', 0)
        assert result.status_code == 201 and result.json()['playlist_result'] == 'added'
        listing = client.get('/api/v1/playlist').json()
        assert listing['revision'] == 1 and [item['artifact_id'] for item in listing['entries']] == [second]
        events = client.get('/api/v1/activity?category=playlist').json()['events']
        assert any(event['action'] == 'auto_added' and event['subject_id'] == second for event in events)
        with sqlite3.connect(database) as db:
            assert db.execute('SELECT action, origin FROM playlist_events').fetchall() == [('added', 'approval')]
            assert db.execute('SELECT count(*) FROM playlist_playback_lease').fetchone() == (0,)
        # Explicit removal stays removed on a redundant approval.
        entry = listing['entries'][0]['id']
        assert client.post(f'/api/v1/playlist/entries/{entry}/remove', json={'expected_revision': 1}).status_code == 200
        assert decision(client, second, 'approved', 1).json()['playlist_result'] == 'already_approved'
        assert client.get('/api/v1/playlist').json()['entries'] == []
        assert decision(client, second, 'rejected', 2).status_code == 201
        assert decision(client, second, 'approved', 3).json()['playlist_result'] == 'added'
        assert len(client.get('/api/v1/playlist').json()['entries']) == 1
    finally:
        engine.dispose()


def test_full_playlist_does_not_lose_approval_and_rules_preserve_legacy_updates(tmp_path, monkeypatch):
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setattr(playlist, 'MAX_ENTRIES', 1)
        first, second = [make_track(tmp_path, queue, spec, name) for name in ('first', 'overflow')]
        assert rules(client, 0).status_code == 200
        # A client unaware of the new field must not switch it off.
        saved = client.put('/api/v1/playlist/rules', json={'repeat': True, 'skip_invalid': False, 'expected_revision': 1})
        assert saved.json()['auto_add_approved'] is True
        assert client.put('/api/v1/playlist/rules', json={'repeat': True, 'skip_invalid': False,
                          'auto_add_approved': None, 'expected_revision': 2}).status_code == 422
        assert decision(client, first, 'approved', 0).json()['playlist_result'] == 'added'
        overflow = decision(client, second, 'approved', 0)
        assert overflow.status_code == 201 and overflow.json()['playlist_result'] == 'full'
        assert client.get(f'/api/v1/tracks/{second}/decisions').json()[0]['decision'] == 'approved'
        assert len(client.get('/api/v1/playlist').json()['entries']) == 1
    finally:
        engine.dispose()


def test_concurrent_approvals_append_without_overwriting(tmp_path, monkeypatch):
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        artifacts = [make_track(tmp_path, queue, spec, f'concurrent-auto-{i}') for i in range(2)]
        assert rules(client, 0).status_code == 200
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda item: decision(client, item, 'approved', 0), artifacts))
        assert all(response.status_code == 201 and response.json()['playlist_result'] == 'added' for response in outcomes)
        result = client.get('/api/v1/playlist').json()
        assert result['revision'] == 2 and {item['artifact_id'] for item in result['entries']} == set(artifacts)
    finally:
        engine.dispose()


def test_failure_between_decision_and_append_rolls_back_both(tmp_path, monkeypatch):
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'atomic-failure')
        assert rules(client, 0).status_code == 200
        original = playlist._record
        def fail_after_flush(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError('synthetic failure')
        monkeypatch.setattr(playlist, '_record', fail_after_flush)
        with pytest.raises(RuntimeError, match='synthetic failure'):
            decision(client, track, 'approved', 0)
        assert client.get(f'/api/v1/tracks/{track}/decisions').json() == []
        assert client.get('/api/v1/playlist').json() == {'revision': 0, 'entries': []}
        assert client.get('/api/v1/activity?category=playlist').json()['events'] == []
    finally:
        engine.dispose()


def test_approved_track_already_present_is_not_duplicated(tmp_path, monkeypatch):
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'existing')
        assert rules(client, 0).status_code == 200
        assert decision(client, track, 'approved', 0).json()['playlist_result'] == 'added'
        assert decision(client, track, 'rejected', 1).status_code == 201
        response = decision(client, track, 'approved', 2)
        assert response.json()['playlist_result'] == 'already_present'
        assert client.get('/api/v1/playlist').json()['revision'] == 1
        assert len(client.get('/api/v1/playlist').json()['entries']) == 1
    finally:
        engine.dispose()


def test_invalid_source_or_file_cannot_approve_or_auto_add(tmp_path, monkeypatch):
    _, engine, queue, spec, client, feed, _, xml, _ = fixture_queue(tmp_path, monkeypatch)
    try:
        broken, stale = [make_track(tmp_path, queue, spec, name) for name in ('broken-auto', 'stale-auto')]
        assert rules(client, 0).status_code == 200
        file = tmp_path / 'music-artifacts' / f'{broken}.wav'
        original = file.read_bytes(); file.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        assert decision(client, broken, 'approved', 0).status_code == 409
        xml[0] = b'<rss><channel><item><guid>1</guid><title>Zmenena zprava</title></item></channel></rss>'
        assert client.post(f'/api/v1/feeds/{feed["id"]}/refresh').status_code == 200
        assert decision(client, stale, 'approved', 0).status_code == 409
        assert client.get('/api/v1/playlist').json()['entries'] == []
        assert client.get(f'/api/v1/tracks/{stale}/decisions').json() == []
    finally:
        engine.dispose()


def test_backup_and_previous_database_upgrade_preserve_rule_and_events(tmp_path, monkeypatch):
    database, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'backup-auto')
    assert rules(client, 0).status_code == 200
    assert decision(client, track, 'approved', 0).json()['playlist_result'] == 'added'
    archive = tmp_path / 'auto.zip'; backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'; backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT auto_add_approved FROM playlist_rules').fetchone() == (1,)
        assert db.execute('SELECT origin FROM playlist_events').fetchone() == ('approval',)
    engine.dispose()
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
        db.execute('ALTER TABLE playlist_rules DROP COLUMN auto_add_approved')
        db.execute('ALTER TABLE playlist_events DROP COLUMN origin')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0029_playback_history'")
    old_archive = tmp_path / 'old.zip'; backup_bundle.create_backup(tmp_path, old_archive, source_schema='0029_playback_history')
    old_restored = tmp_path / 'old-restored'; backup_bundle.restore_backup(old_archive, old_restored)
    upgrade_database(database)
    for path in (database, old_restored / 'newsrs.sqlite3'):
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (backup_bundle.SCHEMA,)
            assert db.execute('SELECT repeat, skip_invalid, auto_add_approved FROM playlist_rules').fetchone() == (0, 0, 0)
            assert db.execute('SELECT origin FROM playlist_events').fetchone() == ('manual',)
