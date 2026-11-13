import asyncio
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from mcp import Client
from mcp.client.stdio import StdioServerParameters
from pydantic import TypeAdapter, ValidationError
import pytest

from newsrs.backup_bundle import create_backup, restore_backup
from test_agent_audio_api import auth
from test_agent_news_write import seed, READ, WRITE


def fixture_history(tmp_path,monkeypatch):
    ui,api,feed,article,body=seed(tmp_path,monkeypatch)
    root='/api/v1/articles/'+article['id']
    assert ui.post(root+'/decision',json={'decision':'selected'}).status_code==200
    body[0]=b'<rss><channel><item><guid>id-1</guid><title>Druhe zneni</title><description>text verze</description></item></channel></rss>'
    assert ui.post('/api/v1/feeds/'+feed['id']+'/refresh').status_code==200
    assert ui.post(root+'/decision',json={'decision':'rejected'}).status_code==200
    return ui,api,article


def test_history_cursor_scope_and_backup(tmp_path,monkeypatch):
    ui,api,article=fixture_history(tmp_path,monkeypatch);root='/api/v1/articles/'+article['id']
    assert api.get(root+'/revisions',headers=auth(WRITE)).status_code==403
    first=api.get(root+'/revisions?limit=1',headers=auth(READ))
    assert first.status_code==200 and first.headers['cache-control']=='private, no-store'
    page=first.json();assert page['next_after']==1 and page['items'][0]['title']=='Prvni'
    assert 'summary' not in page['items'][0]
    second=api.get(root+'/revisions?limit=1&after=1',headers=auth(READ)).json()
    assert second['next_after'] is None and second['items'][0]['title']=='Druhe zneni'
    revision_id=second['items'][0]['id']
    revision=api.get(root+'/revisions/'+revision_id,headers=auth(READ)).json()
    assert revision['article_id']==article['id'] and revision['summary']=='text verze'
    assert api.get(root+'/revisions/'+str(uuid4()),headers=auth(READ)).status_code==404
    assert api.get('/api/v1/articles/'+str(uuid4())+'/revisions/'+revision_id,headers=auth(READ)).status_code==404
    assert api.get(root+'/revisions?limit=26',headers=auth(READ)).status_code==422
    decisions=api.get(root+'/decisions?limit=1',headers=auth(READ)).json()
    assert decisions['next_after']==1 and decisions['items'][0]['origin']=='manual'
    assert api.get(root+'/decisions?limit=1&after=1',headers=auth(READ)).json()['items'][0]['decision']=='rejected'
    assert ui.post(root+'/decision',json={'decision':'selected'}).status_code==200
    assert api.get(root+'/decisions?limit=1&after=2',headers=auth(READ)).json()['items'][0]['decision']=='selected'
    archive=tmp_path/'history.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
    assert api.get(root+'/revisions/'+revision_id,headers=auth(READ)).json()==revision
    assert api.get(root+'/decisions?limit=1',headers=auth(READ)).json()==decisions
    api.close();ui.close()


def test_actual_mcp_reads_history(tmp_path,monkeypatch):
    ui,api,article=fixture_history(tmp_path,monkeypatch);backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_NEWS_TOKEN=READ)
    process=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/articles',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_NEWS_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS'})
        async def exercise():
            async with Client(params) as mcp:
                first=await mcp.call_tool('list_article_revisions',{'article_id':article['id'],'limit':1})
                assert not first.is_error and first.structured_content['next_after']==1
                second=await mcp.call_tool('list_article_revisions',{'article_id':article['id'],'limit':1,'after':1})
                assert not second.is_error and second.structured_content['items'][0]['title']=='Druhe zneni'
                revision_id=second.structured_content['items'][0]['id']
                detail=await mcp.call_tool('get_article_revision',{'article_id':article['id'],'revision_id':revision_id})
                assert not detail.is_error and detail.structured_content['summary']=='text verze'
                decisions=await mcp.call_tool('list_article_decisions',{'article_id':article['id'],'limit':1})
                assert not decisions.is_error and decisions.structured_content['next_after']==1
                assert decisions.structured_content['items'][0]['origin']=='manual'
                assert (await mcp.call_tool('get_article_revision',{'article_id':str(uuid4()),'revision_id':revision_id})).is_error
        asyncio.run(exercise())
    finally:
        process.terminate();process.wait(timeout=10);api.close();ui.close()


def test_history_reports_recorded_provenance_and_rejects_conflict(tmp_path,monkeypatch):
    ui,api,article=fixture_history(tmp_path,monkeypatch);root='/api/v1/articles/'+article['id']
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        first,second=[row[0] for row in db.execute('SELECT id FROM article_decisions WHERE article_id=? ORDER BY sequence',(article['id'],))]
        db.execute("INSERT INTO article_auto_selections(decision_id,rule_revision,terms_json,matched_term,max_age_hours) VALUES(?,1,'[\"zpráva\"]','zpráva',24)",(first,))
        db.execute('INSERT INTO article_agent_decisions(decision_id) VALUES(?)',(second,))
    result=api.get(root+'/decisions',headers=auth(READ))
    assert result.status_code==200
    assert [(item['origin'],item['rule_revision']) for item in result.json()['items']]==[('automatic',1),('agent',None)]
    assert result.json()['items'][0]['terms']==['zpráva']
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('INSERT INTO article_agent_decisions(decision_id) VALUES(?)',(first,))
    from fastapi.testclient import TestClient
    broken=TestClient(api.app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234),raise_server_exceptions=False)
    assert broken.get(root+'/decisions',headers=auth(READ)).status_code==500
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DELETE FROM article_agent_decisions WHERE decision_id=?',(first,))
        db.execute("UPDATE article_auto_selections SET matched_term='jiný výraz' WHERE decision_id=?",(first,))
    assert broken.get(root+'/decisions',headers=auth(READ)).status_code==500
    broken.close();api.close();ui.close()


def test_decision_cannot_reference_another_articles_revision(tmp_path,monkeypatch):
    ui,api,feed,article,body=seed(tmp_path,monkeypatch);root='/api/v1/articles/'+article['id']
    assert ui.post(root+'/decision',json={'decision':'selected'}).status_code==200
    body[0]=b'<rss><channel><item><guid>id-1</guid><title>Prvni</title></item><item><guid>id-2</guid><title>Druha</title></item></channel></rss>'
    assert ui.post('/api/v1/feeds/'+feed['id']+'/refresh').status_code==200
    other=next(item for item in ui.get('/api/v1/articles').json() if item['id']!=article['id'])
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        with pytest.raises(sqlite3.IntegrityError,match='Revision does not belong to article'):
            db.execute('UPDATE article_decisions SET revision_id=? WHERE article_id=?',(other['current_revision_id'],article['id']))
        # Simulate a damaged database after proving the normal trigger blocks it.
        db.execute('DROP TRIGGER ck_decision_revision_update')
        db.execute('UPDATE article_decisions SET revision_id=? WHERE article_id=?',(other['current_revision_id'],article['id']))
    from fastapi.testclient import TestClient
    broken=TestClient(api.app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234),raise_server_exceptions=False)
    assert broken.get(root+'/decisions',headers=auth(READ)).status_code==500
    assert api.get(root+'/revisions/'+other['current_revision_id'],headers=auth(READ)).status_code==404
    broken.close();api.close();ui.close()


def test_mcp_history_models_reject_coercions_and_inconsistent_cursor():
    from newsrs.agent_article_history import RevisionPage
    from newsrs.mcp_audio_server import _article_history_check
    from mcp.server.mcpserver.exceptions import ToolError
    article_id,revision_id=str(uuid4()),str(uuid4())
    item={'id':revision_id,'sequence':1,'title':'Test','captured_at':'2026-11-12T12:00:00Z','inferred':False}
    base={'article_id':article_id,'items':[item],'next_after':1}
    adapter=TypeAdapter(RevisionPage)
    valid=adapter.validate_json(json.dumps(base))
    assert _article_history_check(valid,article_id,0,1)==valid
    for changed in ({**item,'sequence':True},{**item,'sequence':'1'},{**item,'inferred':'false'}):
        with pytest.raises(ValidationError):adapter.validate_json(json.dumps({**base,'items':[changed]}))
    with pytest.raises(ToolError):_article_history_check(valid,article_id,1,1)
    with pytest.raises(ToolError):_article_history_check(valid,str(uuid4()),0,1)
