from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session
from test_job_queue import fixture_queue
from test_agent_audio_api import auth, client

TOKEN = 'N' * 43


def setup_data(tmp_path, monkeypatch):
    _, engine, _, _, ui, feed, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', TOKEN)
    ids = {}
    for name in ('error', 'conflict', 'paused', 'ignored'):
        ids[name] = ui.post('/api/v1/feeds', json={'title': name, 'url': f'https://{name}.example/rss'}).json()['id']
    now = datetime.now(timezone.utc).isoformat()
    with Session(engine) as db:
        db.execute(text("UPDATE feeds SET last_refresh_error='error' WHERE id IN (:error,:paused)"), ids)
        db.execute(text('UPDATE feeds SET enabled=0 WHERE id=:paused'), ids)
        for name in ('conflict', 'ignored'):
            db.execute(text('INSERT INTO feed_conflict_records (id,feed_id,fingerprint,snapshot,first_seen,last_seen,ignored_at) VALUES (:id,:feed,:fingerprint,:snapshot,:now,:now,:ignored)'),
                       {'id': str(uuid4()), 'feed': ids[name], 'fingerprint': name * 8, 'snapshot': '{}', 'now': now, 'ignored': now if name == 'ignored' else None})
        db.commit()
    return engine, ui, client(), ids


def test_filter_matches_alert_and_agent_pagination(tmp_path, monkeypatch):
    engine, ui, agent, ids = setup_data(tmp_path, monkeypatch)
    try:
        expected = {ids['error'], ids['conflict']}
        all_feeds = ui.get('/api/v1/feeds/attention-list').json()
        assert {x['id'] for x in all_feeds if x['attention_required']} == expected
        assert all(type(x['attention_required']) is bool for x in all_feeds)
        assert {x['id'] for x in ui.get('/api/v1/feeds?attention_only=true').json()} == expected
        assert next(x['count'] for x in ui.get('/api/v1/alerts').json()['issues'] if x['key'] == 'feeds') == 2
        assert agent.get('/api/v1/feeds?attention_only=true').status_code == 401
        pages = [agent.get('/api/v1/feeds', headers=auth(TOKEN), params={'attention_only': True, 'limit': 1, 'offset': i}).json() for i in range(3)]
        assert {pages[0][0]['id'], pages[1][0]['id']} == expected and pages[2] == []
        with Session(engine) as db:
            db.execute(text('UPDATE feeds SET last_refresh_error=NULL WHERE id=:id'), {'id': ids['error']})
            db.execute(text('UPDATE feed_conflict_records SET ignored_at=:now WHERE feed_id=:id'), {'now': datetime.now(timezone.utc).isoformat(), 'id': ids['conflict']})
            db.commit()
        assert ui.get('/api/v1/feeds?attention_only=true').json() == []
        assert not any(x['attention_required'] for x in ui.get('/api/v1/feeds/attention-list').json())
    finally:
        engine.dispose()


def test_real_mcp_filter(tmp_path, monkeypatch):
    import asyncio, os, socket, subprocess, sys, time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request, urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    engine, _, _, ids = setup_data(tmp_path, monkeypatch)
    backend = Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    env = os.environ.copy(); env.update(NEWSRS_DATA_DIR=str(tmp_path), NEWSRS_AGENT_NEWS_TOKEN=TOKEN, PYTHONPATH=str(backend))
    process = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--port', str(port)], cwd=backend, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/feeds', headers=auth(TOKEN)), timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Service did not start')
        params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], cwd=backend, env={'PYTHONPATH': str(backend), 'NEWSRS_AGENT_AUDIO_PORT': str(port), 'NEWSRS_AGENT_NEWS_TOKEN': TOKEN, 'NEWSRS_MCP_ALLOWED_SCOPES': 'NEWS'})
        async def exercise():
            async with Client(params) as mcp:
                response = await mcp.call_tool('list_feeds', {'attention_only': True})
                assert not response.is_error and {x['id'] for x in response.structured_content['items']} == {ids['error'], ids['conflict']}
        asyncio.run(exercise())
    finally:
        process.terminate(); out, err = process.communicate(timeout=10); engine.dispose()
    assert TOKEN not in out + err
