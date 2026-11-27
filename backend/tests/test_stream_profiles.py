from previous_schema import remove_feed_assignment_schema

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import sqlite3

import pytest
from fastapi.testclient import TestClient

from newsrs import backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.stream_profiles import Draft, inspect_draft


@pytest.fixture
def stream_client(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    return TestClient(app)


def test_recommendations_unknowns_fractional_fps_and_upload_estimate():
    draft = Draft(name='YouTube studio', platform='youtube', video_kbps=5000,
                  fps_numerator=30, fps_denominator=1, measured_upload_kbps=7000,
                  measured_at='2026-11-01T00:00:00Z')
    result = inspect_draft(draft, datetime(2026, 11, 2, 12, tzinfo=timezone.utc))
    issues = {item['code']: item for item in result['issues']}
    assert result['estimate_kbps'] == 6154 and result['aspect_ratio'] == '16:9'
    assert result['verdict'] == 'unknown' and not result['applied']
    assert issues['youtube_bitrate_recommendation']['severity'] == 'warning'
    assert '8000' in issues['youtube_bitrate_recommendation']['message']
    assert issues['encoder_unknown']['severity'] == 'unknown'
    assert issues['upload_stale']['severity'] == 'warning'
    fractional = inspect_draft(draft.model_copy(update={'fps_numerator': 30000, 'fps_denominator': 1001}),
                               datetime(2026, 11, 2, tzinfo=timezone.utc))
    assert fractional['fps'] == {'numerator': 30000, 'denominator': 1001}
    assert 'youtube_bitrate_unknown' in {i['code'] for i in fractional['issues']}
    assert 'youtube_bitrate_recommendation' not in {i['code'] for i in fractional['issues']}


def test_kick_rules_are_dated_and_do_not_invent_bitrate_interpretation():
    draft = Draft(name='Kick studio', platform='kick', width=2560, height=1440, fps_numerator=61,
                  video_codec='hevc', rate_control='vbr', audio_channels=1, video_kbps=9000)
    fresh = inspect_draft(draft, datetime(2026, 11, 2, tzinfo=timezone.utc))
    issues = {item['code']: item for item in fresh['issues']}
    assert fresh['verdict'] == 'unsupported'
    assert {'kick_codec', 'kick_rate', 'kick_resolution', 'kick_fps', 'kick_audio_channels'} <= issues.keys()
    assert issues['kick_video_bitrate_exceeds_limit']['severity'] == 'unsupported'
    assert issues['kick_bitrate_scope']['severity'] == 'unknown'
    assert not any(i['code'] == 'kick_bitrate_unsupported' for i in fresh['issues'])
    stale = inspect_draft(draft, datetime(2027, 3, 1, tzinfo=timezone.utc))
    assert stale['catalog_stale'] and stale['verdict'] == 'unknown'
    assert all(item['severity'] != 'unsupported' for item in stale['issues'])
    incorrect_clock = inspect_draft(draft, datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert incorrect_clock['catalog_stale'] and incorrect_clock['verdict'] == 'unknown'


def test_kick_bitrate_boundary_keeps_ambiguous_audio_scope_unknown():
    now = datetime(2026, 11, 6, tzinfo=timezone.utc)
    draft = Draft(name='Kick', platform='kick', video_kbps=8000, audio_kbps=128)
    at_limit = {item['code']: item for item in inspect_draft(draft, now)['issues']}
    assert 'kick_video_bitrate_exceeds_limit' not in at_limit
    assert at_limit['kick_bitrate_scope']['severity'] == 'unknown'
    above_limit = inspect_draft(draft.model_copy(update={'video_kbps': 8001}), now)
    assert {item['code']: item['severity'] for item in above_limit['issues']}['kick_video_bitrate_exceeds_limit'] == 'unsupported'
    stale = inspect_draft(draft.model_copy(update={'video_kbps': 8001}), datetime(2027, 3, 1, tzinfo=timezone.utc))
    assert {item['code']: item['severity'] for item in stale['issues']}['kick_video_bitrate_exceeds_limit'] == 'unknown'


def test_drafts_are_saved_per_target_with_history_and_optimistic_lock(stream_client, tmp_path):
    client = stream_client
    payload = {'name': 'Hlavní kanál', 'platform': 'youtube', 'account_label': 'Kanál A'}
    assert client.post('/api/v1/stream-profiles', json={**payload, 'stream_key': 'secret'}).status_code == 422
    first = client.post('/api/v1/stream-profiles', json=payload)
    assert first.status_code == 201
    profile = first.json(); assert profile['revision'] == 1
    assert client.post('/api/v1/stream-profiles', json={'name': 'Kick', 'platform': 'kick'}).status_code == 201
    assert len(client.get('/api/v1/stream-profiles').json()) == 2
    updated = {**profile['draft'], 'video_kbps': 8000, 'expected_revision': 1}
    assert client.put(f"/api/v1/stream-profiles/{profile['id']}", json=updated).json()['revision'] == 2
    assert client.put(f"/api/v1/stream-profiles/{profile['id']}", json=updated).status_code == 409
    history = client.get(f"/api/v1/stream-profiles/{profile['id']}/history").json()
    assert [item['revision'] for item in history] == [2, 1]
    assert history[1]['draft']['video_kbps'] == 6000
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('UPDATE stream_profile_revisions SET config_json=? WHERE profile_id=?', ('{}', profile['id']))
    assert client.get('/api/v1/stream-profiles/capabilities').json()['obs'] == 'not_connected'
    assert client.post('/api/v1/stream-profiles/apply', json={}).status_code in (404, 405)


def test_conflicting_simultaneous_edits_do_not_overwrite(stream_client):
    profile = stream_client.post('/api/v1/stream-profiles', json={'name': 'Souběh', 'platform': 'custom'}).json()
    def change(bitrate):
        return stream_client.put(f"/api/v1/stream-profiles/{profile['id']}",
                                 json={**profile['draft'], 'video_kbps': bitrate, 'expected_revision': 1}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(change, (4000, 5000)))
    assert statuses == [200, 409]


def test_invalid_inputs_are_rejected_and_do_not_echo_secrets(stream_client):
    base = {'name': 'A', 'platform': 'youtube'}
    for patch in ({'fps_denominator': 0}, {'fps_numerator': 121}, {'width': 1279},
                  {'measured_upload_kbps': 5000}, {'measured_at': '2026-11-02T10:00:00'},
                  {'stream_key': 'never-echo-this'}):
        response = stream_client.post('/api/v1/stream-profiles/validate', json={**base, **patch})
        assert response.status_code == 422 and 'never-echo-this' not in response.text


def test_backup_roundtrip_keeps_profile_history(stream_client, tmp_path, monkeypatch):
    client = stream_client
    profile = client.post('/api/v1/stream-profiles', json={'name': 'Záloha profilu', 'platform': 'youtube'}).json()
    client.put(f"/api/v1/stream-profiles/{profile['id']}", json={**profile['draft'], 'video_kbps': 8000, 'expected_revision': 1})
    archive = tmp_path / 'profiles.zip'
    backup_bundle.create_backup(tmp_path, archive)
    destination = tmp_path / 'restored'
    backup_bundle.restore_backup(archive, destination)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(destination))
    assert client.get('/api/v1/stream-profiles').json()[0]['revision'] == 2
    assert len(client.get(f"/api/v1/stream-profiles/{profile['id']}/history").json()) == 2


def test_restore_older_0014_archive_migrates_to_current_schema(stream_client, tmp_path, monkeypatch):
    del stream_client
    db_path = tmp_path / 'newsrs.sqlite3'
    with sqlite3.connect(db_path) as db:
        db.execute('DROP TABLE visual_scene_overlays')
        db.execute('DROP TABLE plugin_generations')
        db.execute('DROP TABLE lyric_document_sources')
        db.execute('DROP TABLE lyric_generation_sources')
        for table in ('playlist_playback_lease', 'visual_scene_items', 'visual_scene_revisions', 'visual_scenes', 'visual_assets'):
            db.execute(f'DROP TABLE {table}')
        db.execute('DROP TABLE stream_profile_revisions')
        db.execute('DROP TABLE stream_profiles')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_conflicts')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0014_lyric_providers'")
    archive = tmp_path / 'old.zip'
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0014_lyric_providers')
    backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    destination = tmp_path / 'from-old'
    backup_bundle.restore_backup(archive, destination)
    with sqlite3.connect(destination / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (latest,)
        assert db.execute('SELECT COUNT(*) FROM stream_profiles').fetchone() == (0,)
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
