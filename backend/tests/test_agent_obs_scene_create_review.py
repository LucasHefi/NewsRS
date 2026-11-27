import asyncio
from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from newsrs import agent_obs_scene_create as create, agent_obs_scene_create_review as review
from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.db import create_sqlite_engine
from test_agent_obs_scene_create_prepare import configure, proposal
from test_obs_scene import SceneObs, fixture


@pytest.fixture(autouse=True)
def clear_prepared():
    with review._guard:
        review._prepared.clear()
    yield
    with review._guard:
        review._prepared.clear()


def test_review_claim_replay_and_restore(tmp_path, monkeypatch):
    _, scene = fixture(tmp_path, monkeypatch)
    with SceneObs() as obs:
        configure(monkeypatch, obs)
        with Session(create_sqlite_engine(tmp_path / 'newsrs.sqlite3')) as session:
            data = proposal(scene)
            pending = asyncio.run(review.submit(data, session))
            assert pending.status == 'pending' and not obs.scenes
            assert asyncio.run(review.submit(data, session)) == pending
            with pytest.raises(HTTPException):
                review.claim(data.request_id, session)
            session.rollback()
            assert review.accept(data.request_id, session).status == 'approved'
            claimed, prepared = review.claim(data.request_id, session)
            assert claimed.status == 'running'
            replay, second = review.claim(data.request_id, session)
            assert replay.status == 'running' and second is None
            outcome = asyncio.run(create.execute(prepared, session))
            result = review.finish(data.request_id, outcome['outcome'], session)
            assert result.status == 'completed' and result.result == 'created'
            assert review.claim(data.request_id, session) == (result, None)
            assert obs.requests.count('CreateScene') == 1
            second = proposal(scene)
            assert asyncio.run(review.submit(second, session)).status == 'pending'
        archive = tmp_path / 'backup.zip'
        create_backup(tmp_path, archive)
        restored = tmp_path / 'restored'
        restore_backup(archive, restored)
        with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
            assert db.execute('SELECT status FROM agent_obs_scene_create_requests WHERE id=?', (second.request_id,)).fetchone() == ('expired',)
            assert db.execute('SELECT result FROM agent_obs_scene_create_requests WHERE id=?', (data.request_id,)).fetchone() == ('created',)
            db.execute("UPDATE agent_obs_scene_create_requests SET snapshot_json='{}' WHERE id=?", (data.request_id,))
        with pytest.raises(BackupError):
            create_backup(restored, tmp_path / 'bad.zip')


def test_policy_changes_and_disconnected_result(tmp_path, monkeypatch):
    _, scene = fixture(tmp_path, monkeypatch)
    with SceneObs(drop='CreateScene') as obs:
        configure(monkeypatch, obs)
        with Session(create_sqlite_engine(tmp_path / 'newsrs.sqlite3')) as session:
            data = proposal(scene)
            assert asyncio.run(review.submit(data, session)).status == 'pending'
            review.accept(data.request_id, session)
            review.update_settings(review.PolicyInput(mode='direct', expected_revision=1), session)
            with pytest.raises(HTTPException):
                review.claim(data.request_id, session)
            session.rollback()
            other = proposal(scene)
            assert asyncio.run(review.submit(other, session)).status == 'approved'
            _, prepared = review.claim(other.request_id, session)
            outcome = asyncio.run(create.execute(prepared, session))
            assert outcome['outcome'] == 'unknown'
            result = review.finish(other.request_id, outcome['outcome'], session)
            assert result.status == 'uncertain' and result.result is None
            assert review.claim(other.request_id, session) == (result, None)
            assert obs.requests.count('CreateScene') == 1


def test_upgrade_0109_backup_and_restore(tmp_path, monkeypatch):
    _, _ = fixture(tmp_path, monkeypatch)
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests')
        db.execute('DROP TABLE agent_obs_scene_create_policy')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0109_agent_obs_vst_dialog'")
    archive = tmp_path / 'old.zip'
    create_backup(tmp_path, archive, source_schema='0109_agent_obs_vst_dialog')
    restored = tmp_path / 'restored'
    restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == ('0125_article_images',)
        assert db.execute('SELECT count(*) FROM agent_obs_scene_create_requests').fetchone() == (0,)


def test_concurrent_claim_and_restored_running_request(tmp_path, monkeypatch):
    client, scene = fixture(tmp_path, monkeypatch)
    with SceneObs() as obs:
        configure(monkeypatch, obs)
        engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
        data = proposal(scene)
        with Session(engine) as session:
            assert asyncio.run(review.submit(data, session)).status == 'pending'
        root = '/api/v1/agent-obs-scene-create'
        assert client.get(root + '/settings').json() == {'revision':1, 'mode':'review'}
        assert client.get(root + '/requests').json()[0]['proposal']['request_id'] == data.request_id
        assert client.post(root + '/requests/' + data.request_id + '/accept').json()['status'] == 'approved'
        def claim():
            with Session(engine) as session:
                return review.claim(data.request_id, session)
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: claim(), range(2)))
        assert sum(prepared is not None for _, prepared in claims) == 1
        assert all(receipt.status == 'running' for receipt, _ in claims)
        archive = tmp_path / 'running.zip'
        create_backup(tmp_path, archive)
        restored = tmp_path / 'restored'
        restore_backup(archive, restored)
        with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
            assert db.execute('SELECT status,result FROM agent_obs_scene_create_requests WHERE id=?', (data.request_id,)).fetchone() == ('uncertain',None)
        assert not obs.scenes
