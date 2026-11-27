from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from newsrs.backup_bundle import create_backup, restore_backup
from test_job_queue import fixture_queue


def test_manual_mutations_keep_exact_receipts_across_later_revisions_and_restore(tmp_path, monkeypatch):
    _, engine, _, _, client, _, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    try:
        def write(path, body, request_id, status=200):
            response = client.post(path, json=body, headers={'X-NewsRS-Request-ID': request_id})
            assert response.status_code == status, response.text
            return response.json()

        def lookup(request_id):
            response = client.get(f'/api/v1/lyrics/mutation-receipts/{request_id}')
            assert response.status_code == 200
            assert response.headers['Cache-Control'] == 'no-store'
            return response.json()

        create_id, edit_id, approve_id, unchanged_id = [str(uuid4()) for _ in range(4)]
        body = {'article_id': article['id'], 'article_revision_id': article['current_revision_id'],
                'title': 'Test', 'body': 'Rozpracovaný text'}
        with ThreadPoolExecutor(max_workers=2) as clients:
            def create(_):
                return write('/api/v1/lyrics', body, create_id, 201)
            a, b = list(clients.map(create, range(2)))
        assert a['id'] == b['id'] and a['current']['id'] == b['current']['id']
        assert a['origin'] == 'manual'
        path = '/api/v1/lyrics/' + a['id']
        draft_id = a['current']['id']
        write('/api/v1/lyrics', {**body, 'title': 'Jiný vstup'}, create_id, 409)
        edit_payload = {'expected_revision_id': draft_id, 'title': 'Test', 'body': 'Dokončený text'}
        edited = write(path + '/revisions', edit_payload, edit_id)
        assert edited['current']['editor'] == 'unknown'
        edit_revision = edited['current']['id']
        approved = write(path + '/approval', {'expected_revision_id': edit_revision}, approve_id)
        approved_revision = approved['current']['id']
        write(path + '/approval', {'expected_revision_id': approved_revision}, unchanged_id)
        assert len(client.get(path + '/revisions').json()) == 3
        assert write(path + '/revisions', edit_payload, edit_id)['current']['id'] == edit_revision
        assert lookup(edit_id) == {'request_id': edit_id, 'operation': 'edit',
                                   'document_id': a['id'], 'expected_revision_id': draft_id,
                                   'result_revision_id': edit_revision}
        assert lookup(approve_id)['result_revision_id'] == approved_revision
        assert lookup(unchanged_id)['result_revision_id'] == approved_revision

        archive = tmp_path / 'backup.zip'
        restored = tmp_path / 'restored'
        create_backup(tmp_path, archive)
        restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert lookup(create_id)['result_revision_id'] == draft_id
        assert lookup(edit_id)['result_revision_id'] == edit_revision
        assert client.get(path).json()['current']['id'] == approved_revision
        assert client.get('/api/v1/lyrics/mutation-receipts/' + str(uuid4())).status_code == 404
    finally:
        engine.dispose()
