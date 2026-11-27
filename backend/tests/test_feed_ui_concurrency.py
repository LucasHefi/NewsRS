from fastapi.testclient import TestClient
from newsrs.main import app
from newsrs.migrate import upgrade_database


def test_source_edit_rejects_concurrent_change_and_retains_both_fields(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    source = client.post('/api/v1/feeds', json={'title':'Original', 'url':'https://example.org/rss'}).json()
    path = '/api/v1/feeds/' + source['id']
    version = client.get('/api/v1/feeds/attention-list').json()[0]['configuration_version']
    assert client.patch(path, json={'title':'Agent', 'expected_version':version}).status_code == 200
    conflict = client.patch(path, json={'title':'Rozpracováno', 'expected_version':version})
    assert conflict.status_code == 409
    current = client.get('/api/v1/feeds/attention-list').json()[0]
    assert current['title'] == 'Agent'
    assert current['configuration_version'] == version + 1
    assert client.patch(path, json={'title':'Rozpracováno', 'expected_version':current['configuration_version']}).status_code == 200


def test_delete_rejects_source_changed_since_confirmation(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title':'Original', 'url':'https://example.org/feed'}).json()
    path = '/api/v1/feeds/' + feed['id']
    assert client.patch(path, json={'title':'Updated'}).status_code == 200
    assert client.delete(path + '?expected_version=0').status_code == 409
    assert client.get('/api/v1/feeds').json()[0]['title'] == 'Updated'
    assert client.delete(path + '?expected_version=1').status_code == 204
