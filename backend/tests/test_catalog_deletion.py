from hashlib import sha256
from uuid import uuid4
import wave

import pytest

from newsrs.backup_bundle import create_backup, restore_backup
from newsrs.job_queue import JobConflict, JobSpec
from test_job_queue import fixture_queue


def test_delete_catalog_entries_preserves_refs_and_survives_restore(tmp_path, monkeypatch):
    database, _, queue, spec, client, _, _, _, _ = fixture_queue(tmp_path, monkeypatch)
    root = '/api/v1/'
    style_path = root + 'music/styles'
    set_path = root + 'creation-sets'
    prompt = client.post(root + 'prompts', json={'name': 'Text', 'instruction': 'Napiš píseň.'}).json()
    style = client.post(style_path, json={'id': str(uuid4()), 'name': 'Jemný styl', 'instruction': 'piano'}).json()
    style_url = style_path + '/' + style['style_id']
    latest = client.put(style_url, json={'name': style['name'], 'instruction': 'soft piano',
                                       'expected_revision_id': style['id']}).json()
    preset = client.post(set_path, json={'id': str(uuid4()), 'name': 'Ranní sada',
                         'style_revision_id': latest['id'], 'prompt_revision_id': prompt['current']['id']}).json()
    preset_url = set_path + '/' + preset['set_id']

    def remove(path, revision):
        return client.request('DELETE', path, json={'expected_revision_id': revision})

    assert remove(style_url, style['id']).status_code == 409
    referenced = remove(style_url, latest['id'])
    assert referenced.status_code == 409 and 'Ranní sada' in referenced.json()['detail']
    job = JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 45, 42,
                  style='soft piano', style_revision_id=latest['id'], creation_set_revision_id=preset['id'])
    queued, _ = queue.enqueue('archived-style-track', job)
    lease = queue.claim()
    artifact = queued.id
    audio_root = database.parent / 'music-artifacts'
    audio_root.mkdir(mode=0o700, exist_ok=True)
    audio = audio_root / f'{artifact}.wav'
    with wave.open(str(audio), 'wb') as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(48000)
        stream.writeframes(bytes(400))
    raw = audio.read_bytes()
    queue.finish_artifact(artifact, lease.token, sha256(raw).hexdigest(),
                          {'bytes': len(raw), 'frames': 100, 'sample_rate': 48000, 'channels': 2, 'sample_width': 2})

    assert remove(preset_url, preset['id']).status_code == 204
    assert remove(style_url, latest['id']).status_code == 204
    assert remove(style_url, latest['id']).status_code == 204
    assert client.get(set_path).json() == []
    assert all(item['style_id'] != style['style_id'] for item in client.get(style_path).json())
    assert client.get(style_url).status_code == 404
    assert client.get(preset_url).status_code == 404
    assert client.post(preset_url + '/prepare', json={'expected_revision_id': preset['id']}).status_code == 409
    assert client.get(style_path + '/revisions/' + style['id']).json() == style
    detail = client.get(root + 'tracks/' + artifact + '/detail').json()
    assert detail['generation']['style']['name'] == latest['name']
    assert detail['generation']['preset']['name'] == preset['name']
    with pytest.raises(JobConflict, match='byl smazán'):
        queue.enqueue('new-archived-style-track', JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 45, 42,
                                                         style='soft piano', style_revision_id=latest['id']))

    archive = tmp_path / 'catalog.zip'
    create_backup(database.parent, archive)
    restored = tmp_path / 'restored'
    restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get(set_path).json() == []
    assert all(item['style_id'] != style['style_id'] for item in client.get(style_path).json())
    assert client.get(root + 'tracks/' + artifact + '/detail').status_code == 200


def test_running_wizard_protects_preset_and_style_override(tmp_path, monkeypatch):
    _, _, _, _, client, _, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    root = '/api/v1/'
    style_path = root + 'music/styles'
    set_path = root + 'creation-sets'
    prompt = client.post(root + 'prompts', json={'name': 'Text', 'instruction': 'Napiš píseň.'}).json()
    style = client.post(style_path, json={'id': str(uuid4()), 'name': 'Výchozí', 'instruction': 'piano'}).json()
    override = client.post(style_path, json={'id': str(uuid4()), 'name': 'Vlastní', 'instruction': 'bass'}).json()
    preset = client.post(set_path, json={'id': str(uuid4()), 'name': 'Sada',
                         'style_revision_id': style['id'], 'prompt_revision_id': prompt['current']['id']}).json()
    result = client.post(root + 'song-wizard', json={'request_id': str(uuid4()), 'article_id': article['id'],
                         'article_revision_id': article['current_revision_id'], 'creation_set_revision_id': preset['id'],
                         'style_revision_id': override['id'], 'model': 'test', 'endpoint': 'http://127.0.0.1:11434'})
    assert result.status_code == 200, result.text
    assert client.request('DELETE', style_path + '/' + override['style_id'],
                          json={'expected_revision_id': override['id']}).status_code == 409
    assert client.request('DELETE', set_path + '/' + preset['set_id'],
                          json={'expected_revision_id': preset['id']}).status_code == 409
