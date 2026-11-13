from datetime import datetime,timedelta,timezone
from uuid import uuid4
from sqlalchemy.orm import Session
from newsrs import agent_statistics,alert_history,alerts
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

WORKFLOW='2'*43
ACTIVITY='3'*43
SYSTEM='4'*43
ALERTS='5'*43

def setup(tmp_path,monkeypatch):
    _,engine,_,_,ordinary,_,article,_,lyric=fixture_queue(tmp_path,monkeypatch)
    for name,token in [('WORKFLOW',WORKFLOW),('ACTIVITY',ACTIVITY),('SYSTEM_METRICS',SYSTEM),('ALERTS_READ',ALERTS)]:
        monkeypatch.setenv('NEWSRS_AGENT_'+name+'_TOKEN',token)
    return engine,ordinary,client(),article,lyric

def sample(stamp,gpu_stamp=None):
    return {'observed_at':stamp,'sample_seconds':0.3,'cpu':{'utilization_percent':30.0,'source':'synthetic'},
        'memory':{'values':{'total_bytes':100,'available_bytes':40,'used_estimate_bytes':60},'source':'synthetic'},
        'gpu':{'devices':[{'index':0,'name':'Synthetic GPU','utilization_percent':None,'memory_used_bytes':None,'memory_total_bytes':1000,'temperature_celsius':None}],
               'source':'synthetic',**({'observed_at':gpu_stamp} if gpu_stamp is not None else {})},
        'network':{'interfaces':[{'interface':'test0','receive_bytes_per_second':None,'send_bytes_per_second':20}],'truncated':False,'source':'synthetic'},
        'thermal':{'sensors':None,'truncated':False,'source':'synthetic'}}

def test_scoped_workflow_related_activity_and_alert_history(tmp_path,monkeypatch):
    engine,ordinary,api,article,lyric=setup(tmp_path,monkeypatch)
    try:
        response=api.get('/api/v1/workflow/status',headers=auth(WORKFLOW))
        assert response.status_code==200 and response.json()==ordinary.get('/api/v1/workflow/status').json()
        assert response.headers['cache-control']=='private, no-store'
        assert api.get('/api/v1/workflow/status',headers=auth(ACTIVITY)).status_code==403
        assert api.get('/api/v1/workflow/articles/'+article['id']+'/lyrics',headers=auth(WORKFLOW)).json()=={'related_lyrics_exist':True}
        assert api.get('/api/v1/workflow/articles/not-uuid/lyrics',headers=auth(WORKFLOW)).status_code==422
        page=api.get('/api/v1/activity',headers=auth(ACTIVITY),params={'category':'lyric','limit':1})
        assert page.status_code==200 and len(page.json()['events'])==1 and lyric['current']['body'] not in page.text
        assert api.get('/api/v1/activity',headers=auth(WORKFLOW)).status_code==403
        assert api.get('/api/v1/activity',headers=auth(ACTIVITY),params={'limit':26}).status_code==422
        assert api.get('/api/v1/activity',headers=auth(ACTIVITY),params={'cursor':'bad'}).status_code==422
        monkeypatch.setattr(alerts,'disk_available',lambda:None)
        monkeypatch.setattr(alerts,'gpu_conditions',lambda *args:('unknown',None,None))
        snapshot=api.get('/api/v1/alerts',headers=auth(ALERTS))
        assert snapshot.status_code==200 and snapshot.json()['checks']['disk']=='unknown' and snapshot.json()['checks']['obs']=='not_monitored'
        assert api.get('/api/v1/alerts',headers=auth(SYSTEM)).status_code==403
        with Session(engine) as session:assert alert_history.record_observation(session,snapshot.json())
        history=api.get('/api/v1/alert-history',headers=auth(ALERTS),params={'limit':1})
        assert history.status_code==200 and len(history.json()['events'])==1 and history.json()['next_before']
        older=api.get('/api/v1/alert-history',headers=auth(ALERTS),params={'limit':1,'before':history.json()['next_before']})
        assert older.status_code==200 and older.json()['events'][0]['id']<history.json()['events'][0]['id']
        assert api.get('/api/v1/obs-alert-history',headers=auth(ALERTS)).json()['state']=='disabled'
        assert api.get('/api/v1/live-alert-history',headers=auth(ALERTS)).json()['last_observed_at'] is None
    finally:engine.dispose()

def test_system_freshness_unknown_and_gpu_stale(tmp_path,monkeypatch):
    engine,_,api,_,_=setup(tmp_path,monkeypatch)
    try:
        now=datetime.now(timezone.utc)
        monkeypatch.setattr(agent_statistics.system_metrics.collector,'get',lambda:sample(now.isoformat(),(now-timedelta(seconds=20)).isoformat()))
        response=api.get('/api/v1/system/metrics',headers=auth(SYSTEM))
        assert response.status_code==200,response.text
        value=response.json();assert value['state']=='observed' and value['gpu_state']=='stale' and value['sample']['gpu']['devices'] is None
        assert value['sample']['cpu']['utilization_percent']==30 and value['sample']['network']['interfaces'][0]['receive_bytes_per_second'] is None
        assert api.get('/api/v1/system/metrics',headers=auth(ALERTS)).status_code==403
        monkeypatch.setattr(agent_statistics.system_metrics.collector,'get',lambda:sample((now-timedelta(seconds=30)).isoformat()))
        assert api.get('/api/v1/system/metrics',headers=auth(SYSTEM)).json()=={'state':'unknown','reason':'stale','gpu_state':None,'sample':None}
        monkeypatch.setattr(agent_statistics.system_metrics.collector,'get',lambda:{'bad':'value'})
        assert api.get('/api/v1/system/metrics',headers=auth(SYSTEM)).json()['state']=='unknown'
    finally:engine.dispose()

def test_activity_marks_agent_lyric_provenance(tmp_path,monkeypatch):
    from test_agent_lyric_review import setup as lyric_setup,WRITE as APPROVE
    _,engine,ordinary,api,article,lyric=lyric_setup(tmp_path,monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_ACTIVITY_TOKEN',ACTIVITY)
        data={'request_id':str(uuid4()),'expected_revision_id':lyric['current']['id']}
        assert api.post('/api/v1/lyrics/'+lyric['id']+'/review',headers=auth(APPROVE),json=data).status_code==200
        assert ordinary.post('/api/v1/agent-lyric-reviews/requests/'+data['request_id']+'/accept').status_code==200
        events=api.get('/api/v1/activity',headers=auth(ACTIVITY),params={'category':'lyric'}).json()['events']
        assert any(e['subject_id']==lyric['id'] and e['action']=='agent_approved' for e in events)
        assert not any(e['subject_id']==lyric['id'] and e['action']=='agent_draft' for e in events)
    finally:engine.dispose()

def test_real_stdio_client_reads_statistics_and_history(tmp_path,monkeypatch):
    import asyncio
    import os
    from pathlib import Path
    import socket
    import subprocess
    import sys
    import time
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    from fastapi import Response
    engine,_,_,article,_=setup(tmp_path,monkeypatch)
    monkeypatch.setattr(alerts,'disk_available',lambda:None)
    monkeypatch.setattr(alerts,'gpu_conditions',lambda *args:('unknown',None,None))
    with Session(engine) as session:
        snapshot=alerts.alerts(Response(),session)
        assert alert_history.record_observation(session,snapshot)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1]
    bootstrap='''from datetime import datetime,timezone
from newsrs import system_metrics,alerts
now=lambda:datetime.now(timezone.utc).isoformat()
def fake():
 return {'observed_at':now(),'sample_seconds':0.3,'cpu':{'utilization_percent':30.0,'source':'synthetic'},'memory':{'values':None,'source':'synthetic'},'gpu':{'devices':None,'source':'synthetic'},'network':{'interfaces':None,'truncated':False,'source':'synthetic'},'thermal':{'sensors':None,'truncated':False,'source':'synthetic'}}
system_metrics.collector.get=fake
alerts.disk_available=lambda:None
alerts.gpu_conditions=lambda *args:('unknown',None,None)
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env['PYTHONPATH']=str(backend)
    process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/workflow/status',headers=auth(WORKFLOW)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_WORKFLOW_TOKEN':WORKFLOW,
            'NEWSRS_AGENT_ACTIVITY_TOKEN':ACTIVITY,'NEWSRS_AGENT_SYSTEM_METRICS_TOKEN':SYSTEM,'NEWSRS_AGENT_ALERTS_READ_TOKEN':ALERTS,
            'NEWSRS_MCP_ALLOWED_SCOPES':'WORKFLOW,ACTIVITY,SYSTEM_METRICS,ALERTS_READ'})
        async def exercise():
            async with Client(params) as mcp:
                names={x.name for x in (await mcp.list_tools()).tools}
                assert names=={'get_workflow_summary','get_article_related_lyrics','get_agent_capabilities','get_agent_platform_support','check_agent_permission','list_activity','get_system_metrics','get_alerts','get_agent_review_summary','list_alert_history','list_obs_alert_history','list_live_alert_history','get_alert_thresholds','get_alert_settings_request'}
                permission=await mcp.call_tool('check_agent_permission',{'scope':'ACTIVITY'})
                assert not permission.is_error and permission.structured_content=={'scope':'ACTIVITY','authorized':True}
                assert (await mcp.call_tool('check_agent_permission',{'scope':'NEWS'})).is_error
                assert (await mcp.call_tool('check_agent_permission',{'scope':'INVALID'})).is_error
                assert (await mcp.call_tool('get_workflow_summary',{})).structured_content['approved_lyrics']==1
                assert (await mcp.call_tool('get_article_related_lyrics',{'article_id':article['id']})).structured_content['related_lyrics_exist']
                first=await mcp.call_tool('list_activity',{'category':'lyric','limit':1})
                assert not first.is_error and len(first.structured_content['events'])==1 and first.structured_content['next_cursor']
                second=await mcp.call_tool('list_activity',{'category':'lyric','limit':1,'cursor':first.structured_content['next_cursor']})
                assert not second.is_error and second.structured_content['events'][0]['id']!=first.structured_content['events'][0]['id']
                assert (await mcp.call_tool('list_activity',{'category':'music','cursor':first.structured_content['next_cursor']})).is_error
                system=await mcp.call_tool('get_system_metrics',{})
                assert not system.is_error and system.structured_content['sample']['memory']['values'] is None and system.structured_content['gpu_state']=='unavailable'
                alert=await mcp.call_tool('get_alerts',{})
                assert not alert.is_error and alert.structured_content['checks']['disk']=='unknown' and alert.structured_content['checks']['obs']=='not_monitored'
                for tool in ('list_alert_history','list_obs_alert_history','list_live_alert_history'):
                    result=await mcp.call_tool(tool,{'limit':1})
                    assert not result.is_error,str(result.content)
                    if tool=='list_alert_history':
                        assert result.structured_content['next_before']
                        older=await mcp.call_tool(tool,{'limit':1,'before':result.structured_content['next_before']})
                        assert not older.is_error and older.structured_content['events'][0]['id']<result.structured_content['events'][0]['id']
            wrong=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
                'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_WORKFLOW_TOKEN':WORKFLOW,
                'NEWSRS_AGENT_ACTIVITY_TOKEN':'x'*43,'NEWSRS_MCP_ALLOWED_SCOPES':'WORKFLOW,ACTIVITY'})
            async with Client(wrong) as mcp:
                result=await mcp.call_tool('check_agent_permission',{'scope':'ACTIVITY'})
                assert result.is_error and 'x'*43 not in str(result.content)
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert all(x not in out+err for x in (WORKFLOW,ACTIVITY,SYSTEM,ALERTS))

def test_agent_draft_is_distinguished_in_activity(tmp_path,monkeypatch):
    from test_agent_lyrics import seed,payload,WRITE
    ordinary,api,_,articles,_=seed(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_ACTIVITY_TOKEN',ACTIVITY)
    created=api.post('/api/v1/lyrics',headers=auth(WRITE),json=payload(articles))
    assert created.status_code==200
    events=api.get('/api/v1/activity',headers=auth(ACTIVITY),params={'category':'lyric'}).json()['events']
    assert any(e['subject_id']==created.json()['document_id'] and e['action']=='agent_draft' for e in events)

def test_mcp_discards_sample_stale_after_transport(monkeypatch):
    from newsrs import mcp_audio_server as mcp
    now=datetime.now(timezone.utc)
    data=agent_statistics.SystemSample.model_validate(sample((now-timedelta(seconds=30)).isoformat()))
    result=agent_statistics.SystemView(state='observed',reason=None,gpu_state='available',sample=data)
    monkeypatch.setattr(mcp,'_json_response',lambda *args:result)
    assert mcp.get_system_metrics().model_dump()=={'state':'unknown','reason':'stale','gpu_state':None,'sample':None}


def test_windows_style_interface_alias_is_not_discarded():
    value=sample(datetime.now(timezone.utc).isoformat())
    value['network']['interfaces'][0]['interface']='Rozhraní '+('x'*150)+' (123)'
    assert agent_statistics.SystemSample.model_validate(value).network.interfaces[0].interface.endswith('(123)')

def test_mcp_rejects_wrong_category_from_service(monkeypatch):
    import pytest
    from mcp.server.mcpserver.exceptions import ToolError
    from newsrs import mcp_audio_server as mcp
    value=agent_statistics.ActivityPage.model_validate({'events':[{'id':str(uuid4()),'at':'2026-11-11T12:00:00.000000Z',
        'kind':'lyric','subject_id':str(uuid4()),'action':'draft','sequence':1,'title':'Návrh'}],'next_cursor':None})
    monkeypatch.setattr(mcp,'_json_response',lambda *args:value)
    with pytest.raises(ToolError):mcp.list_activity(category='music')
