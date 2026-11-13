from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient

from newsrs.backup_bundle import create_backup, restore_backup
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_agent_audio_api import auth, client as agent_client


def test_recoverable_prompt_revision_concurrent_replay_and_restore(tmp_path, monkeypatch):
    data = tmp_path / 'data'; data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data))
    write, read = 'p' * 43, 'q' * 43
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_WRITE_TOKEN', write)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_TOKEN', read)
    upgrade_database(data / 'newsrs.sqlite3')
    local, agent = TestClient(app), agent_client()
    try:
        original = local.post('/api/v1/prompts', json={'name':'Test', 'instruction':'Původní'}).json()
        prompt_id, first = original['id'], original['current']['id']
        revision_id = str(uuid4())
        body = {'expected_revision_id':first, 'request_revision_id':revision_id, 'instruction':'Původní'}
        path = f'/api/v1/prompts/{prompt_id}/recoverable-revisions'
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: agent.post(path, headers=auth(write), json=body), range(2)))
        assert [r.status_code for r in responses] == [200, 200]
        assert responses[0].json() == responses[1].json()
        assert responses[0].json()['id'] == revision_id and responses[0].json()['sequence'] == 2
        assert agent.post(path, headers=auth(write), json={**body, 'instruction':'Jiné'}).status_code == 409
        assert agent.post(path, headers=auth(write), json={**body, 'expected_revision_id':revision_id}).status_code == 409
        other = local.post('/api/v1/prompts', json={'name':'Druhý', 'instruction':'Původní'}).json()
        assert agent.post(f"/api/v1/prompts/{other['id']}/recoverable-revisions", headers=auth(write),
                          json={**body, 'expected_revision_id':other['current']['id']}).status_code == 409
        assert agent.get(f"/api/v1/prompts/{other['id']}/revisions/{revision_id}", headers=auth(read)).status_code == 404
        assert agent.post(path, headers=auth(read), json=body).status_code == 403
        assert agent.get(f'/api/v1/prompts/{prompt_id}/revisions/{revision_id}', headers=auth(write)).status_code == 403
        assert agent.get(f'/api/v1/prompts/{prompt_id}/revisions/{revision_id}', headers=auth(read)).json() == responses[0].json()
        later = local.post(f'/api/v1/prompts/{prompt_id}/revisions', json={'expected_revision_id':revision_id, 'instruction':'Nové'})
        assert later.status_code == 200
        assert agent.post(path, headers=auth(write), json=body).json() == responses[0].json()
        assert agent.post(path, headers=auth(write), json={**body,'request_revision_id':str(uuid4())}).status_code == 409
        archive = tmp_path / 'backup.zip'; create_backup(data, archive)
        restored = tmp_path / 'restored'; restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert agent.post(path, headers=auth(write), json=body).json() == responses[0].json()
        assert agent.get(f'/api/v1/prompts/{prompt_id}/revisions/{revision_id}', headers=auth(read)).json() == responses[0].json()
    finally:
        agent.close(); local.close()
