import os
import http.client
import hashlib
import json
import io
from pathlib import Path
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import time
import wave
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi.testclient import TestClient
import pytest

from newsrs.agent_audio_api import app
from test_job_queue import fixture_queue
from test_playlist import make_track

PLAYLIST_TOKEN = 'a' * 43
AUDIO_TOKEN = 'b' * 43
OTHER_TOKEN = 'c' * 43
NEWS_TOKEN = 'd' * 43
LYRICS_TOKEN = 'e' * 43
JOBS_TOKEN = 'f' * 43
PLAYBACK_TOKEN = 'g' * 43
SCENES_TOKEN = 'h' * 43
SCENES_WRITE_TOKEN = 'i' * 43
PROMPTS_TOKEN = 'r' * 43
PROMPTS_WRITE_TOKEN = 's' * 43


def test_text_generation_scopes_are_separate(tmp_path, monkeypatch):
    from newsrs.migrate import upgrade_database
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path)); upgrade_database(tmp_path/'newsrs.sqlite3')
    for scope, token in [('READ','8'),('INPUT','9'),('LOCAL','A'),('CLOUD','B'),('PLUGIN','C'),('PLUGIN_READ','D')]:
        monkeypatch.setenv('NEWSRS_AGENT_TEXT_GENERATION_' + scope + '_TOKEN', token * 43)
    api = client(); identifier = str(uuid4())
    assert api.get('/api/v1/text-generations', headers=auth('A'*43)).status_code == 403
    assert api.get('/api/v1/text-generations/' + identifier + '/input', headers=auth('8'*43)).status_code == 403
    assert api.get('/api/v1/text-generations', headers=auth('8'*43)).status_code == 200
    assert api.get('/api/v1/text-generation-plugins', headers=auth('C'*43)).status_code == 403
    payload = {'request_key':str(uuid4()),'article_id':identifier,'article_revision_id':identifier,
        'prompt_id':identifier,'prompt_revision_id':identifier,'title':'T','model':'test','endpoint':'http://127.0.0.1:1234'}
    assert api.post('/api/v1/text-generations/local', headers=auth('8'*43), json=payload).status_code == 403
    cloud = {key:value for key,value in payload.items() if key != 'endpoint'}
    assert api.post('/api/v1/text-generations/cloud', headers=auth('A'*43), json={**cloud,'provider':'openai','confirm_external':True}).status_code == 403
    assert api.post('/api/v1/text-generations/cloud', headers=auth('B'*43), json={**cloud,'provider':'openai','confirm_external':False}).status_code == 422
    plugin = {**cloud, 'plugin_id':'test-plugin','plugin_version':'1.0.0','manifest_sha256':'a'*64,'confirm_plugin':False}
    assert api.post('/api/v1/text-generations/plugin', headers=auth('C'*43), json=plugin).status_code == 422


def client(peer='127.0.0.1'):
    return TestClient(app, base_url='http://127.0.0.1:18766', client=(peer, 1234))


def auth(token):
    return {'Authorization': 'Bearer ' + token}


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('127.0.0.1', timeout=5)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def unix_request(path, method, target, headers=None):
    connection = UnixHTTPConnection(path)
    try:
        connection.request(method, target, headers=headers or {})
        result = connection.getresponse()
        return result.status, result.read(), dict(result.getheaders())
    finally:
        connection.close()


def test_agent_prompt_read_has_separate_scope_and_paginated_history(tmp_path, monkeypatch):
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_TOKEN', PROMPTS_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', NEWS_TOKEN)
    first = ordinary.post('/api/v1/prompts', json={'name':'Česká zpráva', 'instruction':'První znění'}).json()
    ordinary.post('/api/v1/prompts', json={'name':'Jiný prompt', 'instruction':'Jiné znění'})
    changed = ordinary.post(f"/api/v1/prompts/{first['id']}/revisions", json={
        'expected_revision_id':first['current']['id'], 'instruction':'Nové znění'}).json()
    api = client(); base = '/api/v1/prompts'; headers = auth(PROMPTS_TOKEN)
    assert api.get(base).status_code == 401
    assert api.get(base, headers=auth(NEWS_TOKEN)).status_code == 403
    result = api.get(base, params={'q':'česká', 'limit':1}, headers=headers)
    assert result.status_code == 200 and result.headers['cache-control'] == 'private, no-store'
    assert [v['id'] for v in result.json()] == [first['id']]
    ordinary.patch('/api/v1/prompts/'+first['id'], json={'enabled':False})
    assert api.get(base, params={'enabled':'false'}, headers=headers).json()[0]['id'] == first['id']
    assert api.get(base, params={'enabled':'true','q':'Česká'}, headers=headers).json() == []
    assert api.get(base+'/'+first['id'], headers=headers).json()['current']['id'] == changed['current']['id']
    path = base+'/'+first['id']+'/revisions'
    assert api.get(path, params={'limit':1}, headers=headers).json()[0]['instruction'] == 'Nové znění'
    assert api.get(path, params={'limit':1}, headers=headers).json()[0]['prompt_id'] == first['id']
    assert api.get(path, params={'limit':1, 'offset':1}, headers=headers).json()[0]['instruction'] == 'První znění'
    assert api.get(base+'/bad', headers=headers).status_code == 422
    assert api.post(base, headers=headers, json={'name':'Zápis', 'instruction':'Ne'}).status_code == 405
    engine.dispose()


def test_agent_prompt_create_and_revision_are_scoped_and_conflict_safe(tmp_path, monkeypatch):
    import asyncio
    import httpx
    from newsrs.migrate import upgrade_database
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_TOKEN', PROMPTS_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_WRITE_TOKEN', PROMPTS_WRITE_TOKEN)
    async def exercise():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 1234))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:18766') as api:
            identifier = str(uuid4()); path = '/api/v1/prompts/' + identifier
            payload = {'name': 'Agentní', 'instruction': 'První verze'}
            assert (await api.post(path, headers=auth(PROMPTS_TOKEN), json=payload)).status_code == 403
            created = await api.post(path, headers=auth(PROMPTS_WRITE_TOKEN), json=payload)
            assert created.status_code == 201
            first = created.json()
            assert first['id'] == identifier and first['current']['sequence'] == 1
            assert (await api.post(path, headers=auth(PROMPTS_WRITE_TOKEN), json=payload)).status_code == 409
            assert (await api.get(path, headers=auth(PROMPTS_TOKEN))).json() == first
            revision = {'expected_revision_id': first['current']['id'], 'instruction': 'Druhá verze'}
            changed = await api.post(path + '/revisions', headers=auth(PROMPTS_WRITE_TOKEN), json=revision)
            assert changed.status_code == 200 and changed.json()['current']['sequence'] == 2
            assert (await api.post(path + '/revisions', headers=auth(PROMPTS_WRITE_TOKEN), json=revision)).status_code == 409
            history = (await api.get(path + '/revisions', headers=auth(PROMPTS_TOKEN))).json()
            assert [item['instruction'] for item in history] == ['Druhá verze', 'První verze']
            current_id = changed.json()['current']['id']
            concurrent = await asyncio.gather(*[api.post(path + '/revisions', headers=auth(PROMPTS_WRITE_TOKEN),
                json={'expected_revision_id': current_id, 'instruction': content}) for content in ('Třetí A', 'Třetí B')])
            assert sorted(response.status_code for response in concurrent) == [200, 409]
            history = (await api.get(path + '/revisions', headers=auth(PROMPTS_TOKEN))).json()
            assert len(history) == 3 and history[0]['instruction'] in ('Třetí A', 'Třetí B')
    asyncio.run(exercise())


def test_scene_read_scope_is_separate_from_visual_bridge(tmp_path, monkeypatch):
    from test_visual_media import upload
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_SCENES_TOKEN', SCENES_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', NEWS_TOKEN)
    asset = upload(ordinary).json()
    first = ordinary.post('/api/v1/visual/scenes', json={'name': 'Zprávy', 'items': [{'asset_id': asset['id']}],
        'overlays': [{'asset_id': asset['id']}], 'text_layers': [{'content': 'Titulek'}]}).json()
    ordinary.post('/api/v1/visual/scenes', json={'name': 'Hudba'})
    api = client()
    assert api.get('/api/v1/scenes').status_code == 401
    assert api.get('/api/v1/scenes', headers=auth(NEWS_TOKEN)).status_code == 403
    filtered = api.get('/api/v1/scenes', params={'q': 'Zprávy', 'limit': 1}, headers=auth(SCENES_TOKEN))
    assert filtered.status_code == 200 and filtered.headers['cache-control'] == 'private, no-store'
    assert [item['id'] for item in filtered.json()] == [first['id']]
    detail = api.get('/api/v1/scenes/' + first['id'], headers=auth(SCENES_TOKEN))
    assert detail.status_code == 200 and detail.json()['text_layers'][0]['content'] == 'Titulek'
    assert detail.json()['items'][0]['asset_id'] == asset['id'] and detail.json()['overlays'][0]['asset_id'] == asset['id']
    assert api.get('/api/v1/scenes/not-an-id', headers=auth(SCENES_TOKEN)).status_code == 422
    assert api.get('/api/v1/visual/scenes/' + first['id'], headers=auth(SCENES_TOKEN)).status_code == 503
    engine.dispose()


def test_scene_write_requires_separate_scope_full_document_and_revision(tmp_path, monkeypatch):
    from uuid import uuid4
    import sqlite3
    from newsrs import backup_bundle
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    assert ordinary.put('/api/v1/agent-scene-library/settings',json={'mode':'direct','expected_revision':0}).status_code == 200
    monkeypatch.setenv('NEWSRS_AGENT_SCENES_TOKEN', SCENES_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_SCENES_WRITE_TOKEN', SCENES_WRITE_TOKEN)
    api = client(); scene_id = str(uuid4()); url = '/api/v1/scenes/' + scene_id
    data = {'name': 'Návrh', 'items': [], 'overlays': [], 'text_layers': [{'content': 'První'}], 'transition': 'cut', 'confirmed': True}
    assert api.post(url, headers=auth(SCENES_TOKEN), json=data).status_code == 403
    assert api.post(url, headers=auth(SCENES_WRITE_TOKEN), json={**data, 'confirmed': False}).status_code == 422
    assert api.post(url, headers=auth(SCENES_WRITE_TOKEN), json={'name': 'Neúplné', 'confirmed': True}).status_code == 422
    created = api.post(url, headers=auth(SCENES_WRITE_TOKEN), json=data)
    assert created.status_code == 201 and created.json()['revision'] == 1
    assert api.post(url, headers=auth(SCENES_WRITE_TOKEN), json=data).status_code == 409
    updated = {**data, 'name': 'Aktualizace', 'text_layers': [{'content': 'Druhý'}], 'expected_revision': 1}
    assert api.put(url, headers=auth(SCENES_WRITE_TOKEN), json=updated).json()['revision'] == 2
    assert api.put(url, headers=auth(SCENES_WRITE_TOKEN), json=updated).status_code == 409
    assert api.get(url, headers=auth(SCENES_WRITE_TOKEN)).status_code == 403
    missing = {**updated, 'expected_revision': 2, 'items': [{'asset_id': str(uuid4())}]}
    assert api.put(url, headers=auth(SCENES_WRITE_TOKEN), json=missing).status_code == 409
    assert api.get(url, headers=auth(SCENES_TOKEN)).json()['revision'] == 2
    assert ordinary.get('/api/v1/visual/scenes/' + scene_id).json()['text_layers'][0]['content'] == 'Druhý'
    ordinary_change = {'name': 'Místní změna', 'items': [], 'overlays': [], 'text_layers': [], 'transition': 'cut', 'expected_revision': 2}
    assert ordinary.put('/api/v1/visual/scenes/' + scene_id, json=ordinary_change).status_code == 200
    assert [item['origin'] for item in ordinary.get('/api/v1/visual/scenes/' + scene_id + '/history').json()] == ['unknown', 'agent', 'agent']
    history_url = url + '/revisions'
    assert api.get(history_url, headers=auth(SCENES_WRITE_TOKEN)).status_code == 403
    first_page = api.get(history_url, params={'limit': 2}, headers=auth(SCENES_TOKEN)).json()
    assert [row['sequence'] for row in first_page] == [3, 2]
    assert [row['origin'] for row in first_page] == ['unknown', 'agent']
    assert api.get(history_url, params={'limit': 2, 'offset': 2}, headers=auth(SCENES_TOKEN)).json()[0]['sequence'] == 1
    old = api.get(history_url + '/1', headers=auth(SCENES_TOKEN))
    assert old.status_code == 200 and old.json()['name'] == 'Návrh' and old.json()['origin'] == 'agent'
    assert old.json()['text_layers'][0]['content'] == 'První'
    assert api.get(history_url + '/4', headers=auth(SCENES_TOKEN)).status_code == 404
    assert api.get(history_url + '/0', headers=auth(SCENES_TOKEN)).status_code == 422
    assert api.get('/api/v1/scenes/' + str(uuid4()) + '/revisions', headers=auth(SCENES_TOKEN)).status_code == 404
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('DELETE FROM visual_scene_agent_revisions')
    archive = tmp_path / 'agent-scenes.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored-scenes'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert [item['origin'] for item in ordinary.get('/api/v1/visual/scenes/' + scene_id + '/history').json()] == ['unknown', 'agent', 'agent']
    engine.dispose()


def test_old_backup_migrates_scene_history_without_inventing_origin(tmp_path, monkeypatch):
    import sqlite3
    from previous_schema import remove_music_style_schema
    from newsrs import backup_bundle
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    scene = ordinary.post('/api/v1/visual/scenes', json={'name': 'Starší scéna'}).json()
    engine.dispose()
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        remove_music_style_schema(db)
        db.execute('DROP TABLE live_alert_events')
        db.execute('DROP TABLE live_alert_observation')
        db.execute('DROP TABLE visual_scene_agent_revisions')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0048_obs_alert_history'")
    archive = tmp_path / 'old-scene.zip'
    current = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0048_obs_alert_history')
    backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', current)
    restored = tmp_path / 'old-scene-restored'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert ordinary.get('/api/v1/visual/scenes/' + scene['id'] + '/history').json()[0]['origin'] == 'unknown'
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (current,)
        assert db.execute('SELECT COUNT(*) FROM visual_scene_agent_revisions').fetchone() == (0,)


def test_failed_origin_record_rolls_back_scene_change(tmp_path, monkeypatch):
    import sqlite3
    from sqlalchemy.exc import IntegrityError
    from uuid import uuid4
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    assert ordinary.put('/api/v1/agent-scene-library/settings',json={'mode':'direct','expected_revision':0}).status_code == 200
    monkeypatch.setenv('NEWSRS_AGENT_SCENES_WRITE_TOKEN', SCENES_WRITE_TOKEN)
    scene_id = str(uuid4())
    existing = ordinary.post('/api/v1/visual/scenes', json={'name': 'Původní'}).json()
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute("CREATE TRIGGER refuse_test_origin BEFORE INSERT ON visual_scene_agent_revisions BEGIN SELECT RAISE(ABORT, 'test'); END")
    data = {'name': 'Agent', 'items': [], 'overlays': [], 'text_layers': [], 'transition': 'cut', 'confirmed': True}
    with pytest.raises(IntegrityError):
        client().post('/api/v1/scenes/' + scene_id, headers=auth(SCENES_WRITE_TOKEN), json=data)
    with pytest.raises(IntegrityError):
        client().put('/api/v1/scenes/' + existing['id'], headers=auth(SCENES_WRITE_TOKEN), json={**data, 'expected_revision': 1})
    assert ordinary.get('/api/v1/visual/scenes/' + scene_id).status_code == 404
    current = ordinary.get('/api/v1/visual/scenes/' + existing['id']).json()
    assert (current['name'], current['revision']) == ('Původní', 1)
    engine.dispose()


def test_agent_playback_scope_is_separate_and_coordinates_players(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYBACK_TOKEN', PLAYBACK_TOKEN)
    track=make_track(tmp_path, queue, spec, 'agent-playback')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
    entry=ordinary.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':0}).json()['entries'][0]['id']
    api=client(); url='/api/v1/playback/lease'
    assert api.post(url+'/acquire').status_code==401
    assert api.post(url+'/acquire',headers=auth(PLAYLIST_TOKEN)).status_code==403
    assert api.post(url+'/acquire',headers=auth(AUDIO_TOKEN)).status_code==403
    acquired=api.post(url+'/acquire',headers=auth(PLAYBACK_TOKEN))
    assert acquired.status_code==200 and acquired.headers['cache-control']=='private, no-store'
    token=acquired.json()['token']
    assert ordinary.post(url+'/acquire').status_code==409
    assert api.post(url+'/heartbeat',headers=auth(PLAYBACK_TOKEN),json={'token':token,'entry_id':entry}).status_code==200
    assert ordinary.get(url+'/current').json()['reported']['entry_id']==entry
    fake_play='00000000-0000-4000-8000-000000000001'
    assert api.post(url+'/heartbeat',headers=auth(PLAYBACK_TOKEN),json={'token':token,'entry_id':entry,'play_id':fake_play}).status_code==422
    assert api.post(url+'/release',headers=auth(PLAYBACK_TOKEN),json={'token':token}).json()=={'released':True}
    assert ordinary.get(url+'/current').json()=={'reported':None}
    assert ordinary.post(url+'/acquire').status_code==200
    engine.dispose()


def test_scoped_audio_full_range_and_revocation_of_approval(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, _, _, _, _ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    track = make_track(tmp_path, queue, spec, 'agent-test')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    added = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()
    entry = added['entries'][0]['id']
    api = client(); url = f'/api/v1/playlist/entries/{entry}/audio'
    assert api.get('/api/v1/playlist').status_code == 401
    assert api.get('/api/v1/playlist', headers=auth(AUDIO_TOKEN)).status_code == 403
    assert api.get('/api/v1/playlist/rules').status_code == 401
    assert api.get('/api/v1/playlist/rules', headers=auth(AUDIO_TOKEN)).status_code == 403
    assert api.get('/api/v1/playlist/rules', headers=auth(PLAYLIST_TOKEN)).json()['repeat'] is False
    assert api.get(url, headers=auth(PLAYLIST_TOKEN)).status_code == 403
    assert api.get(url, headers=auth(OTHER_TOKEN)).status_code == 401
    result = api.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN))
    assert result.status_code == 200 and result.json()['entries'][0]['id'] == entry
    assert result.json() == ordinary.get('/api/v1/playlist').json()
    assert api.get('/api/v1/playlist', headers={'Authorization': 'bearer ' + PLAYLIST_TOKEN}).status_code == 200
    assert result.headers['cache-control'] == 'private, no-store'
    complete = api.get(url, headers=auth(AUDIO_TOKEN))
    assert complete.status_code == 200 and complete.content == (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()
    partial = api.get(url, headers={**auth(AUDIO_TOKEN), 'Range': 'bytes=2-7'})
    assert partial.status_code == 206 and partial.content == complete.content[2:8]
    assert api.head(url, headers=auth(AUDIO_TOKEN)).status_code == 200
    assert api.get(url, headers={**auth(AUDIO_TOKEN), 'Range': 'bytes=99999-'}).status_code == 416
    assert api.get('/api/v1/playlist/entries/..%2f..%2fetc%2fpasswd/audio', headers=auth(AUDIO_TOKEN)).status_code in (404, 422)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', OTHER_TOKEN)
    assert api.get(url, headers=auth(AUDIO_TOKEN)).status_code == 401
    assert api.get(url, headers=auth(OTHER_TOKEN)).status_code == 200
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
    assert api.get(url, headers=auth(OTHER_TOKEN)).status_code == 409
    assert AUDIO_TOKEN not in complete.text
    engine.dispose()


def test_read_only_news_lyrics_and_jobs_have_independent_scopes(tmp_path, monkeypatch):
    _, engine, queue, spec, _, feed, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('agent-read-test', spec)
    configured = {'NEWS': NEWS_TOKEN, 'LYRICS': LYRICS_TOKEN, 'LYRICS_WRITE': 'h' * 43, 'JOBS': JOBS_TOKEN,
                  'JOBS_WRITE': 'i' * 43, 'JOBS_CANCEL': 'j' * 43,
                  'PLAYLIST': PLAYLIST_TOKEN, 'AUDIO': AUDIO_TOKEN}
    for name, token in configured.items():
        monkeypatch.setenv(f'NEWSRS_AGENT_{name}_TOKEN', token)
    api = client()
    routes = {'NEWS': ['/api/v1/feeds', '/api/v1/articles'],
              'LYRICS': ['/api/v1/lyrics', f"/api/v1/lyrics/{lyric['id']}"],
              'JOBS': ['/api/v1/jobs', f'/api/v1/jobs/{job.id}'],
              'PLAYLIST': ['/api/v1/playlist']}
    for scope, paths in routes.items():
        for path in paths:
            assert api.get(path, headers=auth(configured[scope])).status_code == 200
            assert api.get(path).status_code == 401
            for other, token in configured.items():
                if other != scope:
                    assert api.get(path, headers=auth(token)).status_code == 403
            assert api.post(path, headers=auth(configured[scope])).status_code == (403 if path in ('/api/v1/lyrics', '/api/v1/jobs') else 405)
    missing_audio = '/api/v1/playlist/entries/00000000-0000-0000-0000-000000000001/audio'
    assert api.get(missing_audio, headers=auth(AUDIO_TOKEN)).status_code == 404
    for other, token in configured.items():
        if other != 'AUDIO':
            assert api.get(missing_audio, headers=auth(token)).status_code == 403
    assert api.get('/api/v1/feeds', headers=auth(NEWS_TOKEN)).json()[0]['id'] == feed['id']
    assert api.get('/api/v1/articles?decision=selected&q=Zprava', headers=auth(NEWS_TOKEN)).json()[0]['id'] == article['id']
    short = api.get('/api/v1/lyrics', headers=auth(LYRICS_TOKEN)).json()[0]
    assert short['id'] == lyric['id'] and 'body' not in short
    detail = api.get(f"/api/v1/lyrics/{lyric['id']}", headers=auth(LYRICS_TOKEN)).json()
    assert detail['current']['body'] == 'Sloka' and detail['sources'][0]['article_id'] == article['id']
    assert api.get('/api/v1/jobs', headers=auth(JOBS_TOKEN)).json()[0]['id'] == job.id
    assert api.get('/api/v1/articles?limit=26', headers=auth(NEWS_TOKEN)).status_code == 422
    assert api.get('/api/v1/lyrics/not-a-uuid', headers=auth(LYRICS_TOKEN)).status_code == 422
    assert api.get('/api/v1/jobs/00000000-0000-0000-0000-000000000001', headers=auth(JOBS_TOKEN)).status_code == 404
    assert api.get('/api/v1/feeds', headers={**auth(NEWS_TOKEN), 'Origin': 'http://127.0.0.1:5173'}).status_code == 403
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN', NEWS_TOKEN)
    assert api.get('/api/v1/feeds', headers=auth(NEWS_TOKEN)).status_code == 503
    assert api.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 503
    engine.dispose()


def test_agent_article_filters_before_pagination_and_excludes_stale_decisions(tmp_path, monkeypatch):
    from sqlalchemy.orm import Session
    from newsrs.article_revisions import ensure_current_revision
    from newsrs.models import Article, Feed
    _, engine, _, _, _, feed, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', NEWS_TOKEN)
    with Session(engine) as session:
        first = session.get(Article, article['id'])
        first.title = 'Změněné znění'; ensure_current_revision(session, first)
        other_feed = Feed(title='Další zdroj', url='https://example.org/other')
        session.add(other_feed); session.flush()
        other = Article(feed_id=other_feed.id, identity_key='e'*64, title='Jiná zpráva')
        session.add(other); session.flush(); ensure_current_revision(session, other)
        other_feed_id = other_feed.id
        session.commit()
    api = client(); headers = auth(NEWS_TOKEN)
    selected = api.get('/api/v1/articles', params={'feed_id':feed['id'], 'decision':'selected'}, headers=headers)
    assert selected.status_code == 200 and selected.json()[0]['id'] == article['id'] and selected.json()[0]['decision_stale']
    assert api.get('/api/v1/articles', params={'feed_id':feed['id'], 'decision':'selected', 'current_only':'true'}, headers=headers).json() == []
    filtered = api.get('/api/v1/articles', params={'feed_id':other_feed_id, 'limit':1, 'offset':0}, headers=headers)
    assert [row['feed_id'] for row in filtered.json()] == [other_feed_id]
    assert api.get('/api/v1/articles?feed_id=invalid', headers=headers).status_code == 422
    assert api.get('/api/v1/articles?feed_id='+other_feed_id).status_code == 401
    engine.dispose()


def test_agent_lyric_details_preserve_all_manual_source_versions(tmp_path, monkeypatch):
    from test_lyrics import _manual_multi_fixture
    ordinary, _, articles = _manual_multi_fixture(tmp_path, monkeypatch)
    first, second = articles
    payload = {'article_id': first['id'], 'article_revision_id': first['current_revision_id'], 'title': 'Více zdrojů', 'body': 'Text',
               'additional_sources': [{'article_id': second['id'], 'article_revision_id': second['current_revision_id']}]}
    lyric = ordinary.post('/api/v1/lyrics', json=payload).json()
    monkeypatch.setenv('NEWSRS_AGENT_LYRICS_TOKEN', LYRICS_TOKEN)
    result = client().get(f"/api/v1/lyrics/{lyric['id']}", headers=auth(LYRICS_TOKEN))
    assert result.status_code == 200
    assert [source['article_revision_id'] for source in result.json()['sources']] == [first['current_revision_id'], second['current_revision_id']]
    assert result.json()['sources_current'] is True
    ordinary.post(f"/api/v1/articles/{second['id']}/decision", json={'decision': 'rejected'})
    assert client().get(f"/api/v1/lyrics/{lyric['id']}", headers=auth(LYRICS_TOKEN)).json()['sources_current'] is False


def test_fail_closed_invalid_configuration_and_credential_is_not_echoed(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.delenv('NEWSRS_AGENT_PLAYLIST_TOKEN', raising=False)
    monkeypatch.delenv('NEWSRS_AGENT_AUDIO_TOKEN', raising=False)
    api = client()
    assert api.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', 'short')
    assert api.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', PLAYLIST_TOKEN)
    assert api.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    for headers in ({}, {'Authorization': 'Bearer sensitive-not-valid'},
                    [('Authorization', 'Bearer ' + PLAYLIST_TOKEN), ('Authorization', 'Bearer ' + PLAYLIST_TOKEN)]):
        result = api.get('/api/v1/playlist', headers=headers)
        assert result.status_code == 401
        assert PLAYLIST_TOKEN not in result.text and 'sensitive-not-valid' not in result.text
    assert api.get('/api/v1/playlist?token=' + PLAYLIST_TOKEN).status_code == 401


def test_remote_forwarded_and_browser_requests_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    assert client('192.0.2.2').get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 403
    for extra in ({'Origin': 'http://127.0.0.1:5173'}, {'X-Forwarded-For': '127.0.0.1'}, {'Forwarded': 'for=127.0.0.1'}):
        assert client().get('/api/v1/playlist', headers={**auth(PLAYLIST_TOKEN), **extra}).status_code == 403
    assert client().get('/api/v1/playlist', headers={**auth(PLAYLIST_TOKEN), 'Host': 'evil.example'}).status_code == 400
    assert client().get('/api/v1/health', headers=auth(PLAYLIST_TOKEN)).status_code == 404
    assert client().post('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 405


def test_missing_peer_address_is_not_trusted_by_tcp_launcher(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST_TOKEN)
    assert app.state.unix_listener is False
    no_peer = TestClient(app, base_url='http://127.0.0.1:18766', client=None)
    assert no_peer.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 403


def test_unix_listener_options_do_not_allow_ambiguous_startup():
    for options in (['--unix', '--port', '1234'], ['--unix', '--generate-token']):
        result = subprocess.run([sys.executable, '-m', 'newsrs.agent_audio_api', *options],
                                capture_output=True, text=True, timeout=10)
        assert result.returncode == 2 and result.stdout == ''


def test_token_generator_outputs_distinct_well_formed_values():
    results = [subprocess.run([sys.executable, '-m', 'newsrs.agent_audio_api', '--generate-token'],
                              capture_output=True, text=True, timeout=10, check=True) for _ in range(2)]
    values = [result.stdout.strip() for result in results]
    assert all(re.fullmatch(r'[A-Za-z0-9_-]{43}', value) for value in values)
    assert values[0] != values[1]


def test_local_client_transfers_complete_file_over_real_http(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'agent-http')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()['entries'][0]['id']
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
    env = os.environ.copy()
    env.update(NEWSRS_AGENT_PLAYLIST_TOKEN=PLAYLIST_TOKEN, NEWSRS_AGENT_AUDIO_TOKEN=AUDIO_TOKEN)
    server = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--port', str(port)],
                              cwd=Path(__file__).resolve().parents[1], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        base = f'http://127.0.0.1:{port}'
        for _ in range(100):
            if server.poll() is not None: raise AssertionError('Isolated test server stopped unexpectedly')
            try:
                with urlopen(Request(base + '/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)), timeout=1) as response:
                    assert response.status == 200
                break
            except URLError:
                time.sleep(0.05)
        else:
            raise AssertionError('Isolated test server did not start')
        path = base + f'/api/v1/playlist/entries/{entry}/audio'
        with urlopen(Request(path, headers=auth(AUDIO_TOKEN)), timeout=5) as response:
            assert response.read() == (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()
        with urlopen(Request(path, headers={**auth(AUDIO_TOKEN), 'Range': 'bytes=1-4'}), timeout=5) as response:
            assert response.status == 206 and response.read() == (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()[1:5]
        try:
            urlopen(Request(path, headers=auth(PLAYLIST_TOKEN)), timeout=5)
            raise AssertionError('Wrong scope was accepted')
        except HTTPError as error:
            assert error.code == 403
    finally:
        server.terminate()
        stdout, stderr = server.communicate(timeout=10)
        engine.dispose()
    assert PLAYLIST_TOKEN not in stdout + stderr and AUDIO_TOKEN not in stdout + stderr


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix listener is Linux-only')
def test_private_unix_socket_transfers_only_authorized_audio(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'agent-unix')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
    entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':0}).json()['entries'][0]['id']
    env = os.environ.copy()
    env.update(NEWSRS_AGENT_PLAYLIST_TOKEN=PLAYLIST_TOKEN, NEWSRS_AGENT_AUDIO_TOKEN=AUDIO_TOKEN)
    process = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'],
                               cwd=Path(__file__).resolve().parents[1], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert select.select([process.stdout], [], [], 10)[0], 'Unix server did not report its socket'
        path = Path(process.stdout.readline().strip())
        assert path.name == 'audio.sock' and stat.S_ISSOCK(path.lstat().st_mode)
        assert path.parent.stat().st_uid == os.getuid() and path.parent.stat().st_mode & 0o077 == 0
        assert path.stat().st_mode & 0o077 == 0
        url = f'/api/v1/playlist/entries/{entry}/audio'
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Unix server stopped unexpectedly')
            try:
                status, _, _ = unix_request(path, 'GET', '/api/v1/playlist', auth(PLAYLIST_TOKEN))
                break
            except (OSError, http.client.HTTPException):
                time.sleep(.05)
        else: raise AssertionError('Unix server did not start')
        assert status == 200
        assert unix_request(path, 'GET', url, auth(PLAYLIST_TOKEN))[0] == 403
        assert unix_request(path, 'GET', url)[0] == 401
        status, data, _ = unix_request(path, 'GET', url, auth(AUDIO_TOKEN))
        assert status == 200 and data == (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()
        status, partial, headers = unix_request(path, 'GET', url, {**auth(AUDIO_TOKEN), 'Range':'bytes=1-4'})
        assert status == 206 and partial == data[1:5] and headers['content-range'].startswith('bytes 1-4/')
        assert unix_request(path, 'HEAD', url, auth(AUDIO_TOKEN))[0] == 200
        assert unix_request(path, 'GET', url, {**auth(AUDIO_TOKEN), 'Origin':'http://127.0.0.1'})[0] == 403
        assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
        assert unix_request(path, 'GET', url, auth(AUDIO_TOKEN))[0] == 409
    finally:
        process.terminate()
        stdout, stderr = process.communicate(timeout=10)
        engine.dispose()
    assert process.returncode == 0 and not path.parent.exists()
    assert PLAYLIST_TOKEN not in stdout + stderr and AUDIO_TOKEN not in stdout + stderr


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix listener is Linux-only')
def test_private_unix_socket_cleans_up_on_interrupt(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST_TOKEN)
    monkeypatch.delenv('NEWSRS_AGENT_AUDIO_TOKEN', raising=False)
    process = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'],
                               cwd=Path(__file__).resolve().parents[1], env=os.environ.copy(),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    path = None
    try:
        assert select.select([process.stdout], [], [], 10)[0]
        path = Path(process.stdout.readline().strip())
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Unix server stopped unexpectedly')
            try:
                if unix_request(path, 'GET', '/api/v1/playlist')[0] == 401: break
            except (OSError, http.client.HTTPException): pass
            time.sleep(.05)
        else: raise AssertionError('Unix server did not start')
        process.send_signal(signal.SIGINT)
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0 and path is not None and not path.parent.exists()
        assert PLAYLIST_TOKEN not in stdout + stderr
    finally:
        if process.poll() is None:
            process.kill(); process.communicate(timeout=10)


@pytest.mark.skipif(not sys.platform.startswith('linux') or os.environ.get('NEWSRS_TEST_FLATPAK') != '1', reason='explicit Linux Flatpak integration test')
def test_flatpak_decodes_approved_audio_through_private_unix_socket(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'flatpak-agent-unix')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
    entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':0}).json()['entries'][0]['id']
    expected = (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()
    with wave.open(io.BytesIO(expected), 'rb') as audio:
        expected_pcm = audio.readframes(audio.getnframes())
    env = os.environ.copy()
    env.update(NEWSRS_AGENT_PLAYLIST_TOKEN=PLAYLIST_TOKEN, NEWSRS_AGENT_AUDIO_TOKEN=AUDIO_TOKEN)
    process = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'],
                               cwd=Path(__file__).resolve().parents[1], env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    probe = r'''
import hashlib, http.client, json, os, socket, subprocess, sys
config=json.load(sys.stdin)
class Conn(http.client.HTTPConnection):
 def __init__(self): super().__init__('127.0.0.1', timeout=5)
 def connect(self):
  self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.settimeout(5);self.sock.connect(config['socket'])
def request(path,token,extra=None):
 c=Conn();c.request('GET',path,headers={'Authorization':'Bearer '+token, **(extra or {})});r=c.getresponse();result=(r.status,r.read());c.close();return result
try:
 with socket.create_connection(('127.0.0.1',config['host_port']),timeout=.5): direct=True
except OSError: direct=False
try:
 with open(os.path.join(os.path.dirname(config['socket']),'write-test'),'x') as f: f.write('synthetic')
 writable=True
except OSError: writable=False
path='/api/v1/playlist/entries/'+config['entry']+'/audio'
denied,_=request(path,config['playlist_token'])
code,data=request(path,config['audio_token'])
partial,part=request(path,config['audio_token'],{'Range':'bytes=1-4'})
decoded=subprocess.run(['ffmpeg','-v','error','-i','pipe:0','-f','s16le','pipe:1'],input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,check=True)
print(json.dumps({'host_tcp':direct,'directory_writable':writable,'denied':denied,'audio_status':code,'range_status':partial,
 'range_matches':part==data[1:5],'wav_sha256':hashlib.sha256(data).hexdigest(),'pcm_sha256':hashlib.sha256(decoded.stdout).hexdigest()}))
'''
    path = None
    try:
        assert select.select([process.stdout], [], [], 10)[0]
        path = Path(process.stdout.readline().strip())
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Unix server stopped unexpectedly')
            try:
                if unix_request(path, 'GET', '/api/v1/playlist', auth(PLAYLIST_TOKEN))[0] == 200: break
            except (OSError, http.client.HTTPException): pass
            time.sleep(.05)
        else: raise AssertionError('Unix server did not start')
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sentinel:
            sentinel.bind(('127.0.0.1',0));sentinel.listen(1)
            with socket.create_connection(sentinel.getsockname(), timeout=2):
                incoming, _ = sentinel.accept()
                incoming.close()
            config={'socket':str(path),'entry':entry,'audio_token':AUDIO_TOKEN,'playlist_token':PLAYLIST_TOKEN,
                    'host_port':sentinel.getsockname()[1]}
            command=['flatpak','run','--sandbox','--no-session-bus','--unshare=network','--nosocket=x11',
                     '--nosocket=wayland','--nosocket=pulseaudio','--nodevice=all',f'--filesystem={path.parent}:ro',
                     '--command=python3','com.obsproject.Studio','-I','-S','-c',probe]
            result=subprocess.run(command,input=json.dumps(config),capture_output=True,text=True,timeout=45,check=True)
        answer=json.loads(result.stdout)
        assert answer == {'host_tcp':False,'directory_writable':False,'denied':403,'audio_status':200,'range_status':206,
                          'range_matches':True,'wav_sha256':hashlib.sha256(expected).hexdigest(),'pcm_sha256':hashlib.sha256(expected_pcm).hexdigest()}
        assert AUDIO_TOKEN not in result.stdout+result.stderr and PLAYLIST_TOKEN not in result.stdout+result.stderr
    finally:
        process.terminate(); stdout, stderr=process.communicate(timeout=10);engine.dispose()
    assert path is not None and not path.parent.exists()
    assert AUDIO_TOKEN not in stdout+stderr and PLAYLIST_TOKEN not in stdout+stderr
