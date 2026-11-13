from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from newsrs.agent_feed_context import ConflictPage, CandidateComparison
from test_agent_audio_api import client, auth
from test_feed_conflicts import setup  # shared isolated feed, two articles and simulated RSS

READ = 'n' * 43
WRITE = 'w' * 43


def test_feed_rule_and_conflicts_are_scoped_fresh_and_match_ui(setup, monkeypatch):
    ordinary, feed, _, _, _ = setup
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_WRITE_TOKEN', WRITE)
    agent = client(); path = f"/api/v1/feeds/{feed['id']}"
    for suffix in ('/selection-rule', '/conflicts'):
        assert agent.get(path + suffix).status_code == 401
        assert agent.get(path + suffix, headers=auth(WRITE)).status_code == 403
        assert agent.get(path + suffix, headers={**auth(READ), 'Origin': 'http://127.0.0.1'}).status_code == 403
        assert agent.get('/api/v1/feeds/../bad' + suffix, headers=auth(READ)).status_code in (404, 422)
    assert agent.get(path + '/selection-rule', headers=auth(READ)).json()['revision'] == 0
    assert ordinary.put(path + '/selection-rule', json={'enabled':True, 'terms':['článek'], 'max_age_hours':12, 'expected_revision':0}).status_code == 200
    read = agent.get(path + '/selection-rule', headers=auth(READ))
    assert read.status_code == 200 and 'no-store' in read.headers['cache-control']
    assert read.json()['terms'] == ['článek'] and read.json()['revision'] == 1
    assert ordinary.post(path + '/refresh').json()['conflicts'] == 1
    expected = ordinary.get(path + '/conflicts').json()
    got = agent.get(path + '/conflicts', headers=auth(READ))
    assert got.status_code == 200 and 'no-store' in got.headers['cache-control']
    assert got.json() == expected and len(got.json()['items'][0]['snapshot']['candidates']) == 2
    conflict_id = expected['items'][0]['id']
    candidate_id = expected['items'][0]['snapshot']['candidates'][0]['id']
    comparison_path = path + f'/conflicts/{conflict_id}/candidates/{candidate_id}'
    assert agent.get(comparison_path, headers=auth(WRITE)).status_code == 403
    assert CandidateComparison.model_validate_json(agent.get(comparison_path, headers=auth(READ)).text) == CandidateComparison.model_validate_json(ordinary.get(comparison_path).text)
    assert agent.get(path + f'/conflicts/{conflict_id}/candidates/00000000-0000-4000-8000-000000000001', headers=auth(READ)).status_code == 404
    assert ordinary.post(path + f'/conflicts/{conflict_id}/decision', json={'action':'skip', 'expected_state':'pending'}).status_code == 200
    assert agent.get(path + '/conflicts', headers=auth(READ)).json()['items'] == []
    assert agent.get(path + '/conflicts?state=skipped', headers=auth(READ)).json()['items'][0]['id'] == conflict_id
    assert agent.get(path + '/conflicts?state=bad', headers=auth(READ)).status_code == 422
    assert agent.get(path + '/conflicts?offset=-1', headers=auth(READ)).status_code == 422
    assert agent.get('/api/v1/feeds/00000000-0000-4000-8000-000000000001/conflicts', headers=auth(READ)).status_code == 404
    with pytest.raises(ValidationError):
        ConflictPage.model_validate({'items':[{'id':'broken'}], 'next_offset':None})
