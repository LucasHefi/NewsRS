from datetime import datetime,timedelta,timezone
from uuid import uuid4
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_agent_audio_api import auth
from test_agent_scene_library import setup,proposal,WRITE
from newsrs.alert_history import timestamp

ALERT='Z'*43

def test_each_summary_category_has_a_reachable_ui_heading():
    import re
    from pathlib import Path
    from newsrs.agent_pending_summary import KINDS
    frontend=Path(__file__).resolve().parents[2]/'frontend/src'
    source=(frontend/'agentReviewTargets.ts').read_text()
    database_source=source.split('const databaseReviewTargets = {',1)[1].split('} as const',1)[0]
    targets=dict(re.findall(r"^ '([^']+)':\['(settings|models|music)',",database_source,re.M))
    assert set(targets)==KINDS
    local_source=source.split('export const localReviewTargets = {',1)[1].split('} as const',1)[0]
    targets.update(dict(re.findall(r"^ '([^']+)':\['(settings|models|music)',",local_source,re.M)))
    pages={'settings':(frontend/'SettingsPanel.tsx').read_text(),'models':(frontend/'ModelsPanel.tsx').read_text(),'music':(frontend/'MusicPanel.tsx').read_text()}
    for target,page in targets.items():
        matching=[p for p in frontend.glob('Agent*.tsx') if re.search(r'<h2\b[^>]*\bid=["\']'+re.escape(target)+r'["\']',p.read_text())]
        assert len(matching)==1 and '<'+matching[0].stem in pages[page],(target,page,matching)

def prepare(tmp_path,monkeypatch):
    engine,ui,agent=setup(tmp_path,monkeypatch);monkeypatch.setenv('NEWSRS_AGENT_ALERTS_READ_TOKEN',ALERT)
    scene_id=str(uuid4());request=proposal()
    assert agent.post(f'/api/v1/scenes/{scene_id}/change-requests',headers=auth(WRITE),json=request).status_code==200
    now=datetime.now(timezone.utc)
    with Session(engine) as db:
        for delta in (-60,60):
            db.execute(text('''INSERT INTO agent_hls_control_requests(id,action,input_json,dataset_tag,policy_revision,status,created_at,expires_at)
            VALUES(:id,'start','{}','test',0,'pending',:now,:expiry)'''),{'id':str(uuid4()),'now':now.timestamp(),'expiry':(now+timedelta(seconds=delta)).timestamp()})
            db.execute(text('''INSERT INTO agent_feed_refresh_requests(id,feed_id,expected_version,expected_rule_revision,snapshot_json,policy_revision,status,created_at,expires_at)
            VALUES(:id,:feed,0,0,'{}',0,'pending',:now,:expiry)'''),{'id':str(uuid4()),'feed':str(uuid4()),'now':timestamp(now.isoformat()),'expiry':timestamp((now+timedelta(seconds=delta)).isoformat())})
        db.commit()
    return engine,ui,agent,request

def test_summary_is_private_read_only_and_excludes_expired(tmp_path,monkeypatch):
    engine,ui,agent,request=prepare(tmp_path,monkeypatch)
    try:
        response=ui.get('/api/v1/agent-review-summary');assert response.status_code==200 and response.headers['cache-control']=='private, no-store'
        body=response.json();assert body['coverage']=='database_only'
        assert {x['kind']:x['count'] for x in body['counts']}=={'agent-scene-library':1,'agent-hls-title':1,'agent-feed-refresh':1}
        assert request['name'] not in response.text and request['request_id'] not in response.text
        with Session(engine) as db:assert db.execute(text("SELECT count(*) FROM agent_hls_control_requests WHERE status='pending'")).scalar_one()==2
        assert agent.get('/api/v1/agent-review-summary').status_code==401
        assert agent.get('/api/v1/agent-review-summary',headers=auth(WRITE)).status_code==403
        allowed=agent.get('/api/v1/agent-review-summary',headers=auth(ALERT));assert allowed.status_code==200 and allowed.json()['counts']==body['counts']
        assert ui.post('/api/v1/agent-scene-library/requests/'+request['request_id']+'/reject').status_code==200
        assert 'agent-scene-library' not in {x['kind'] for x in ui.get('/api/v1/agent-review-summary').json()['counts']}
    finally:engine.dispose()

def test_real_mcp_summary(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    engine,_,_,_=prepare(tmp_path,monkeypatch);backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),PYTHONPATH=str(backend))
    process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/agent-review-summary',headers=auth(ALERT)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_ALERTS_READ_TOKEN':ALERT,'NEWSRS_MCP_ALLOWED_SCOPES':'ALERTS_READ'})
        async def exercise():
            async with Client(params) as mcp:
                result=await mcp.call_tool('get_agent_review_summary',{})
                assert not result.is_error and {x['kind']:x['count'] for x in result.structured_content['counts']}=={'agent-scene-library':1,'agent-hls-title':1,'agent-feed-refresh':1}
        asyncio.run(exercise())
    finally:process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert ALERT not in out+err
