"""Search applies to the complete library and current editorial decisions."""
from newsrs.job_queue import JobSpec
from test_job_queue import fixture_queue
from test_playlist import make_track


def test_filter_by_text_includes_old_versions_before_pagination(tmp_path, monkeypatch):
    from uuid import uuid4
    _, _, queue, spec, client, _, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    old = make_track(tmp_path, queue, spec, 'previous-version')
    edited = client.post(f"/api/v1/lyrics/{lyric['id']}/revisions", json={
        'expected_revision_id': lyric['current']['id'], 'title': 'Nová verze', 'body': 'Nový text',
    }).json()
    approved = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id': edited['current']['id']}).json()
    current = make_track(tmp_path, queue, JobSpec(approved['current']['id'], 'yue2', 'model', 10, 42), 'current-version')
    assert client.post(f'/api/v1/tracks/{current}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201

    other = client.post('/api/v1/lyrics', json={'article_id': article['id'], 'article_revision_id': article['current_revision_id'],
        'title': 'Jiný text', 'body': 'Sloka'}).json()
    other = client.post(f"/api/v1/lyrics/{other['id']}/approval", json={'expected_revision_id':other['current']['id']}).json()
    other_spec = JobSpec(other['current']['id'], 'yue2', 'model', 10, 42)
    for i in range(21):
        make_track(tmp_path, queue, other_spec, f'other-{i}')
    assert old not in {item['id'] for item in client.get('/api/v1/tracks?limit=20').json()}
    params = {'lyric_document_id': lyric['id'], 'limit': 1}
    first = client.get('/api/v1/tracks', params=params).json()
    second = client.get('/api/v1/tracks', params={**params, 'offset': 1}).json()
    found = {row['id']: row for row in first + second}
    assert set(found) == {old, current}
    assert not found[old]['lyric_current'] and found[current]['lyric_current']
    assert [row['id'] for row in client.get('/api/v1/tracks', params={'lyric_document_id':lyric['id'], 'status':'approved'}).json()] == [current]
    assert [row['id'] for row in client.get('/api/v1/tracks', params={'lyric_document_id':lyric['id'], 'q':'nová verze'}).json()] == [current]
    assert client.get('/api/v1/tracks', params={'lyric_document_id':str(uuid4())}).json() == []
    assert client.get('/api/v1/tracks', params={'lyric_document_id':'not-a-uuid'}).status_code == 422


def test_search_and_status_filter_before_paging_with_literal_unicode_query(tmp_path, monkeypatch):
    _, engine, queue, spec, client, _, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    lyric = client.post('/api/v1/lyrics', json={'article_id':article['id'], 'article_revision_id':article['current_revision_id'],
        'title':'PŘÍLIŠ 100%_JAS', 'body':'Fiktivní text'}).json()
    lyric = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id':lyric['current']['id']}).json()
    special_spec = JobSpec(lyric['current']['id'], 'yue2', 'model', 10, 42)
    old = make_track(tmp_path, queue, special_spec, 'special-old')
    rest = [make_track(tmp_path, queue, spec, f'ordinary-{i}') for i in range(23)]
    assert old not in {item['id'] for item in client.get('/api/v1/tracks?limit=20').json()}
    response = client.get('/api/v1/tracks', params={'q':'  příliš 100%_jas  ', 'status':'draft', 'limit':1})
    assert response.status_code == 200 and [row['id'] for row in response.json()] == [old]
    assert response.headers['cache-control'] == 'private, no-store'
    assert [row['id'] for row in client.get('/api/v1/tracks', params={'q':'%_'}).json()] == [old]
    assert len(client.get('/api/v1/tracks', params={'q':'ZDROJ'}).json()) == 24
    assert len(client.get('/api/v1/tracks', params={'q':'ZPRAVA'}).json()) == 24
    assert len(client.get('/api/v1/tracks', params={'q':'MODEL'}).json()) == 24
    assert len(client.get('/api/v1/tracks', params={'q':'   '}).json()) == 24
    assert client.get('/api/v1/tracks', params={'q':'x'*201}).status_code == 422
    assert client.get('/api/v1/tracks', params={'status':'unexpected'}).status_code == 422
    selected = client.get('/api/v1/tracks', params={'artifact_id':old, 'limit':1})
    assert selected.status_code == 200 and [row['id'] for row in selected.json()] == [old]
    assert client.get('/api/v1/tracks', params={'artifact_id':'not-a-valid-id'}).status_code == 422
    assert client.get('/api/v1/tracks', params={'artifact_id':'00000000-0000-4000-8000-000000000001'}).json() == []
    assert client.get('/api/v1/tracks', params={'artifact_id':old, 'q':'neshoduje se'}).json() == []
    assert client.post(f'/api/v1/tracks/{old}/decisions',json={'decision':'approved','expected_sequence':0}).status_code == 201
    assert [row['id'] for row in client.get('/api/v1/tracks',params={'q':'příliš','status':'approved'}).json()] == [old]
    assert client.get('/api/v1/tracks',params={'q':'příliš','status':'draft'}).json() == []
    assert client.post(f'/api/v1/tracks/{old}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code == 201
    assert [row['id'] for row in client.get('/api/v1/tracks',params={'status':'rejected'}).json()] == [old]
    assert client.get('/api/v1/tracks',params={'artifact_id':old}).json()[0]['status'] == 'rejected'
    assert client.post(f'/api/v1/tracks/{old}/decisions',json={'decision':'draft','expected_sequence':2}).status_code == 201
    drafts = client.get('/api/v1/tracks',params={'status':'draft','limit':10,'offset':20}).json()
    assert len(drafts) == 4 and old in {row['id'] for row in drafts}
    assert len(rest) == 23
    client.close();engine.dispose()
