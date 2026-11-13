import asyncio
import sqlite3
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from newsrs import agent_obs_scene_create as service
from newsrs.db import create_sqlite_engine
from test_obs_scene import SceneObs, fixture, fixture_playlist_scene


def configure(monkeypatch, obs):
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_PORT', str(obs.port))
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_PASSWORD', 'test-password')
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_PAGE_PORT', '5173')


def proposal(scene, **extra):
    return service.Proposal(request_id=str(uuid4()), visual_scene_id=scene, expected_scene_revision=1, **extra)


def test_preparation_binds_scene_obs_and_configuration(tmp_path, monkeypatch):
    client, scene = fixture(tmp_path, monkeypatch)
    with SceneObs() as obs:
        configure(monkeypatch, obs)
        with Session(create_sqlite_engine(tmp_path / 'newsrs.sqlite3')) as session:
            data = proposal(scene)
            prepared = asyncio.run(service.prepare(data, session))
            assert isinstance(prepared, service.Prepared) and not obs.scenes
            obs.stream = True
            assert asyncio.run(service.execute(prepared, session))['outcome'] == 'conflict'
            assert not obs.scenes
            obs.stream = False
            monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_PAGE_PORT', '5174')
            with pytest.raises(HTTPException):
                asyncio.run(service.execute(prepared, session))
            monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_PAGE_PORT', '5173')
            changed = client.put(f'/api/v1/visual/scenes/{scene}', json={'name':'Změna','expected_revision':1})
            assert changed.status_code == 200, changed.text
            with pytest.raises(HTTPException):
                asyncio.run(service.execute(prepared, session))
            assert not obs.scenes
            session.rollback()
            data = service.Proposal(request_id=str(uuid4()), visual_scene_id=scene, expected_scene_revision=2)
            prepared = asyncio.run(service.prepare(data, session))
            assert asyncio.run(service.execute(prepared, session))['outcome'] == 'created'
            assert len(obs.scenes) == 1


def test_playlist_revision_and_disabled_audio_are_bound(tmp_path, monkeypatch):
    client, scene, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SceneObs(vlc=True) as obs:
        configure(monkeypatch, obs)
        with Session(create_sqlite_engine(tmp_path / 'newsrs.sqlite3')) as session:
            data = proposal(scene, include_playlist_audio=True, expected_playlist_revision=playlist['revision'])
            prepared = asyncio.run(service.prepare(data, session))
            assert not obs.scenes and len(prepared.playlist['ids']) == 2
            reordered = client.put('/api/v1/playlist/order', json={'entry_ids':[entry['id'] for entry in reversed(playlist['entries'])], 'expected_revision':playlist['revision']})
            assert reordered.status_code == 200
            with pytest.raises(HTTPException):
                asyncio.run(service.execute(prepared, session))
            assert not obs.scenes
            session.rollback()
            data = proposal(scene, include_playlist_audio=True, expected_playlist_revision=reordered.json()['revision'])
            prepared = asyncio.run(service.prepare(data, session))
            result = asyncio.run(service.execute(prepared, session))
            assert result['outcome'] == 'created'
            assert obs.payloads[-1][1]['sceneItemEnabled'] is False


def test_preparation_cannot_be_reused_with_copied_dataset(tmp_path, monkeypatch):
    _, scene = fixture(tmp_path, monkeypatch)
    copied = tmp_path / 'copy'
    copied.mkdir()
    with SceneObs() as obs:
        configure(monkeypatch, obs)
        with Session(create_sqlite_engine(tmp_path / 'newsrs.sqlite3')) as session:
            prepared = asyncio.run(service.prepare(proposal(scene), session))
        with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as source, sqlite3.connect(copied / 'newsrs.sqlite3') as target:
            source.backup(target)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(copied))
        with Session(create_sqlite_engine(copied / 'newsrs.sqlite3')) as session:
            with pytest.raises(HTTPException):
                asyncio.run(service.execute(prepared, session))
        assert not obs.scenes and not obs.inputs
