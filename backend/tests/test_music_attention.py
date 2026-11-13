from datetime import datetime,timedelta,timezone
from uuid import uuid4
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_job_queue import fixture_queue
from test_agent_audio_api import auth,client

READ='Z'*43

def setup(tmp_path,monkeypatch):
    _,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN',READ)
    ids={name:queue.enqueue(str(uuid4()),spec)[0].id for name in ('failed','interrupted','old','future','queued')}
    now=datetime.now(timezone.utc)
    def stamp(value):return value.isoformat(timespec='microseconds').replace('+00:00','Z')
    with Session(engine) as session:
        for name,state,when in [('failed','failed',now),('interrupted','interrupted',now),('old','failed',now-timedelta(hours=25)),('future','failed',now+timedelta(hours=1))]:
            session.execute(text('UPDATE generation_jobs SET status=:status,updated_at=:stamp WHERE id=:id'),{'status':state,'stamp':stamp(when),'id':ids[name]})
        session.commit()
    return engine,ui,client(),ids

def test_attention_filter_matches_alerts_and_paginates_before_return(tmp_path,monkeypatch):
    engine,ui,agent,ids=setup(tmp_path,monkeypatch)
    try:
        first=ui.get('/api/v1/music/jobs',params={'attention_only':'true','limit':1}).json()
        second=ui.get('/api/v1/music/jobs',params={'attention_only':'true','limit':1,'offset':1}).json()
        assert {first[0]['id'],second[0]['id']}=={ids['failed'],ids['interrupted']}
        assert ui.get('/api/v1/music/jobs',params={'attention_only':'true','offset':2}).json()==[]
        assert [x['id'] for x in ui.get('/api/v1/music/jobs',params={'attention_only':'true','status':'failed'}).json()]==[ids['failed']]
        alerts=ui.get('/api/v1/alerts').json()
        assert next(x['count'] for x in alerts['issues'] if x['key']=='jobs')==2
        assert agent.get('/api/v1/jobs',params={'attention_only':'true'}).status_code==401
        response=agent.get('/api/v1/jobs',headers=auth(READ),params={'attention_only':'true'})
        assert response.status_code==200 and {x['id'] for x in response.json()}=={ids['failed'],ids['interrupted']}
    finally:engine.dispose()

def test_real_mcp_attention_filter(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    engine,_,_,ids=setup(tmp_path,monkeypatch);backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_JOBS_TOKEN=READ,PYTHONPATH=str(backend))
    process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/jobs',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_JOBS_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'JOBS'})
        async def exercise():
            async with Client(params) as mcp:
                response=await mcp.call_tool('list_jobs',{'attention_only':True})
                assert not response.is_error and {x['id'] for x in response.structured_content['items']}=={ids['failed'],ids['interrupted']}
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err
