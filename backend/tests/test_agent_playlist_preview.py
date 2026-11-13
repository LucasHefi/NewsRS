"""Agent playlist preview and full snapshot validation through actual MCP."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Thread
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from mcp import Client
from mcp.client.stdio import StdioServerParameters
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue
from test_playlist import make_track

READ='p'*43
OTHER='x'*43


def test_playlist_preview_matches_ui_and_real_mcp(tmp_path,monkeypatch):
    _,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN',OTHER)
    agent=client();service=None
    try:
        ids=[]
        for i in range(3):
            track=make_track(tmp_path,queue,spec,'preview-'+str(i))
            assert ui.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
            result=ui.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':i})
            assert result.status_code==201;ids.append(result.json()['entries'][-1]['id'])
        (tmp_path/'music-artifacts'/f'{track}.wav').unlink()
        assert agent.get('/api/v1/playlist/preview').status_code==401
        assert agent.get('/api/v1/playlist/preview',headers=auth(OTHER)).status_code==403
        assert agent.get('/api/v1/playlist/preview',headers={**auth(READ),'Origin':'https://untrusted.example'}).status_code==403
        for query in ('limit=2',f'limit=2&after={ids[0]}',f'after={uuid4()}'):
            got=agent.get('/api/v1/playlist/preview?'+query,headers=auth(READ))
            assert got.status_code==200 and got.headers['cache-control']=='private, no-store'
            assert got.json()==ui.get('/api/v1/playlist/preview?'+query).json()
        assert agent.get('/api/v1/playlist/preview?after=invalid',headers=auth(READ)).status_code==422
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        backend=Path(__file__).resolve().parents[1]
        env={k:v for k,v in os.environ.items() if not (k.startswith('NEWSRS_AGENT_') and k.endswith('_TOKEN'))}
        env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_PLAYLIST_TOKEN=READ)
        service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/playlist/preview',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_PLAYLIST_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'PLAYLIST'})
        async def exercise():
            async with Client(params) as mcp:
                preview=await mcp.call_tool('playlist_preview',{'limit':2,'after':ids[0]})
                assert not preview.is_error and preview.structured_content==ui.get('/api/v1/playlist/preview',params={'limit':2,'after':ids[0]}).json()
                assert preview.structured_content['entries'][-1]['file_present'] is False
                missing=await mcp.call_tool('playlist_preview',{'after':str(uuid4())})
                assert not missing.is_error and missing.structured_content['current_found'] is False and missing.structured_content['total']==0
                full=await mcp.call_tool('playlist_list',{})
                assert not full.is_error and full.structured_content==ui.get('/api/v1/playlist').json()
        asyncio.run(exercise())
    finally:
        if service is not None:service.terminate();service.wait(timeout=10)
        agent.close();ui.close();engine.dispose()


def test_real_mcp_rejects_inconsistent_playlist_responses():
    entry={'id':str(uuid4()),'artifact_id':str(uuid4()),'title':'Skladba','source_title':'Zdroj','article_title':'Zpráva',
           'duration_seconds':5.0,'approved':True,'source_current':True,'lyric_current':True,'file_present':True}
    class Handler(BaseHTTPRequestHandler):
        payload={}
        def do_GET(self):
            raw=json.dumps(self.payload).encode();self.send_response(200);self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    backend=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
        env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(server.server_port),
             'NEWSRS_AGENT_PLAYLIST_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'PLAYLIST'})
    async def exercise():
        async with Client(params) as mcp:
            for invalid in ({'revision':-1,'entries':[]},{'revision':1,'entries':[entry,entry]},
                            {'revision':1,'entries':[{**entry,'id':'invalid'}]},
                            {'revision':1,'entries':[{**entry,'approved':1}]},
                            {'revision':1,'entries':[{**entry,'duration_seconds':float('nan')}]}):
                Handler.payload=invalid;assert (await mcp.call_tool('playlist_list',{})).is_error
            for invalid in ({'revision':1,'entries':[entry],'total':0,'current_found':True},
                            {'revision':1,'entries':[entry],'total':1,'current_found':False},
                            {'revision':1,'entries':[],'total':1,'current_found':True}):
                Handler.payload=invalid;assert (await mcp.call_tool('playlist_preview',{'limit':1})).is_error
            Handler.payload={'revision':1,'entries':[entry],'total':1,'current_found':True}
            assert (await mcp.call_tool('playlist_preview',{'after':entry['id']})).is_error
    try:asyncio.run(exercise())
    finally:server.shutdown();server.server_close();thread.join(timeout=5)


def test_playlist_preview_keeps_revision_and_items_in_one_snapshot(tmp_path,monkeypatch):
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    from starlette.responses import Response
    from newsrs.playlist import preview_playlist
    _,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    ids=[]
    try:
        for index in range(2):
            track=make_track(tmp_path,queue,spec,'snapshot-'+str(index))
            assert ui.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
            result=ui.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':index})
            assert result.status_code==201;ids.append(result.json()['entries'][-1]['id'])
        before=ui.get('/api/v1/playlist/preview?limit=2').json()
        changed=[]
        def reorder_after_revision(_conn,_cursor,statement,_params,_context,_many):
            if not changed and 'FROM playlist_state' in statement:
                changed.append(True)
                import sqlite3
                with sqlite3.connect(tmp_path/'newsrs.sqlite3',timeout=5) as db:
                    db.execute('UPDATE playlist_entries SET position=position+10')
                    db.execute('UPDATE playlist_entries SET position=0 WHERE id=?',(ids[1],))
                    db.execute('UPDATE playlist_entries SET position=1 WHERE id=?',(ids[0],))
                    db.execute("UPDATE playlist_state SET revision=revision+1 WHERE id='main'")
        event.listen(engine,'after_cursor_execute',reorder_after_revision)
        try:
            with Session(engine) as session:observed=preview_playlist(Response(),limit=2,after=None,session=session)
        finally:event.remove(engine,'after_cursor_execute',reorder_after_revision)
        assert changed and observed==before
        after=ui.get('/api/v1/playlist/preview?limit=2').json()
        assert after['revision']==before['revision']+1
        assert [item['id'] for item in after['entries']]==ids[::-1]
    finally:ui.close();engine.dispose()
