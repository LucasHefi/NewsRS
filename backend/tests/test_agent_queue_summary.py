"""Exact queue snapshots through ordinary API, agent API and real stdio MCP."""
import asyncio
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs.job_queue import JobSpec
from test_agent_audio_api import auth
from test_agent_jobs import setup, READ, WRITE


def test_agent_queue_snapshots_match_ui_and_real_mcp(tmp_path,monkeypatch):
    _,engine,queue,ui,agent,data,_=setup(tmp_path,monkeypatch)
    assert agent.get('/api/v1/jobs/active',headers=auth(READ)).json()=={'active':[],'waiting':0}
    assert agent.get('/api/v1/jobs/next',headers=auth(READ)).json()=={'job':None}
    assert agent.get('/api/v1/jobs/active',headers={**auth(READ),'Origin':'https://untrusted.example'}).status_code==403
    spec=JobSpec(data['lyric_revision_id'],'yue2','yue2-3b-q8_0',10,42)
    first,_=queue.enqueue('summary-first',spec)
    active=queue.claim(lease_seconds=120);assert active.job.id==first.id
    unsupported,_=queue.enqueue('summary-unsupported',spec)
    wanted,_=queue.enqueue('summary-supported',spec)
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('UPDATE generation_jobs SET engine=?,model=? WHERE id=?',('future','not-supported',unsupported.id))
    try:
        assert agent.get('/api/v1/jobs/active').status_code==401
        assert agent.get('/api/v1/jobs/next',headers=auth(WRITE)).status_code==403
        for route in ('active','next'):
            response=agent.get('/api/v1/jobs/'+route,headers=auth(READ))
            assert response.status_code==200 and response.headers['cache-control']=='private, no-store'
            assert response.json()==ui.get('/api/v1/music/jobs/'+route).json()
        assert agent.get('/api/v1/jobs/active',headers=auth(READ)).json()['waiting']==2
        assert agent.get('/api/v1/jobs/next',headers=auth(READ)).json()['job']['id']==wanted.id
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        backend=Path(__file__).resolve().parents[1]
        env={k:v for k,v in os.environ.items() if not (k.startswith('NEWSRS_AGENT_') and k.endswith('_TOKEN'))}
        env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_JOBS_TOKEN=READ)
        service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(150):
                if service.poll() is not None:raise AssertionError('Agent stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/jobs/active',headers=auth(READ)),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent unavailable')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_JOBS_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'JOBS'})
            async def exercise():
                async with Client(params) as mcp:
                    summary=await mcp.call_tool('get_music_queue_active',{});assert not summary.is_error,summary
                    following=await mcp.call_tool('get_music_queue_next',{});assert not following.is_error,following
                    assert summary.structured_content==ui.get('/api/v1/music/jobs/active').json()
                    assert following.structured_content==ui.get('/api/v1/music/jobs/next').json()
            asyncio.run(exercise())
        finally:service.terminate();service.wait(timeout=10)
    finally:ui.close();agent.close();engine.dispose()


def test_real_mcp_rejects_invalid_queue_snapshots():
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    import json
    from threading import Thread
    from uuid import uuid4
    job={'id':str(uuid4()),'lyric_revision_id':str(uuid4()),'retry_of_job_id':None,'retry_job_id':None,
         'title':'Syntetická','engine':'yue2','status':'running','model':'yue2-3b-q8_0',
         'duration_seconds':10,'actual_duration_seconds':None,'steps':8,'prevent_early_end':False,
         'progress':None,'progress_stage':None,'failure_code':None,'result_id':None,'queue_origin':'unknown'}
    class Handler(BaseHTTPRequestHandler):
        payload={}
        def do_GET(self):
            raw=json.dumps(self.payload).encode();self.send_response(200)
            self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)))
            self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    backend=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
        env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(server.server_port),
             'NEWSRS_AGENT_JOBS_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'JOBS'})
    async def exercise():
        async with Client(params) as mcp:
            for payload in ({'active':[job,job],'waiting':0},{'active':[job]*21,'waiting':0},
                            {'active':[{**job,'status':'queued'}],'waiting':0}, {'active':[],'waiting':-1}):
                Handler.payload=payload;assert (await mcp.call_tool('get_music_queue_active',{})).is_error
            for payload in ({'job':job},{'job':{**job,'status':'queued','engine':'future'}},
                            {'job':{**job,'status':'queued','id':'invalid'}}):
                Handler.payload=payload;assert (await mcp.call_tool('get_music_queue_next',{})).is_error
            Handler.payload={'job':None};assert not (await mcp.call_tool('get_music_queue_next',{})).is_error
    try:asyncio.run(exercise())
    finally:server.shutdown();server.server_close();thread.join(timeout=5)


def test_active_queue_snapshot_does_not_mix_concurrent_commit(tmp_path,monkeypatch):
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    from uuid import uuid4
    from newsrs.music_api import active_jobs
    from starlette.responses import Response
    _,engine,queue,ui,agent,data,_=setup(tmp_path,monkeypatch)
    spec=JobSpec(data['lyric_revision_id'],'yue2','yue2-3b-q8_0',10,42)
    first,_=queue.enqueue('snapshot-active',spec);assert queue.claim(lease_seconds=120).job.id==first.id
    waiting,_=queue.enqueue('snapshot-waiting',spec)
    changed=[]
    def mutate_after_active_query(_conn,_cursor,statement,_params,_context,_many):
        if not changed and 'FROM generation_jobs' in statement and 'generation_jobs.status IN' in statement:
            changed.append(True)
            with sqlite3.connect(tmp_path/'newsrs.sqlite3',timeout=5) as db:
                db.execute("UPDATE generation_jobs SET status='running',lease_token=?,lease_until=? WHERE id=?",
                           (str(uuid4()),'2099-01-01 00:00:00.000000',waiting.id))
    event.listen(engine,'after_cursor_execute',mutate_after_active_query)
    try:
        with Session(engine) as session:result=active_jobs(Response(),session)
        assert changed and [item['id'] for item in result['active']]==[first.id] and result['waiting']==1
        event.remove(engine,'after_cursor_execute',mutate_after_active_query)
        current=agent.get('/api/v1/jobs/active',headers=auth(READ)).json()
        assert {item['id'] for item in current['active']}=={first.id,waiting.id} and current['waiting']==0
    finally:
        if event.contains(engine,'after_cursor_execute',mutate_after_active_query):event.remove(engine,'after_cursor_execute',mutate_after_active_query)
        ui.close();agent.close();engine.dispose()


def test_active_queue_caps_results_without_hiding_waiting_count(tmp_path,monkeypatch):
    from uuid import uuid4
    _,engine,queue,ui,agent,data,_=setup(tmp_path,monkeypatch)
    spec=JobSpec(data['lyric_revision_id'],'yue2','yue2-3b-q8_0',10,42)
    ids=[queue.enqueue('limit-'+str(i),spec)[0].id for i in range(20)]
    try:
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            for job_id in ids:
                db.execute("UPDATE generation_jobs SET status='running',lease_token=?,lease_until=? WHERE id=?",
                           (str(uuid4()),'2099-01-01 00:00:00.000000',job_id))
        result=agent.get('/api/v1/jobs/active',headers=auth(READ))
        assert result.status_code==200 and len(result.json()['active'])==20 and result.json()['waiting']==0
        assert {x['id'] for x in result.json()['active']}==set(ids)
        assert agent.get('/api/v1/jobs/next',headers=auth(READ)).json()['job'] is None
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute("UPDATE generation_jobs SET status='queued',lease_token=NULL,lease_until=NULL WHERE id=?",(ids[-1],))
        result=agent.get('/api/v1/jobs/active',headers=auth(READ))
        assert len(result.json()['active'])==19 and result.json()['waiting']==1
        assert agent.get('/api/v1/jobs/next',headers=auth(READ)).json()['job']['id']==ids[-1]
    finally:ui.close();agent.close();engine.dispose()
