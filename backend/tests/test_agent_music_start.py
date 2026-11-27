import sqlite3,time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4
from newsrs import agent_music_start as start
from newsrs.backup_bundle import create_backup,restore_backup
from newsrs.job_queue import JobSpec
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

READ='q'*43
WRITE='w'*43

def setup(tmp_path,monkeypatch):
    db,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    spec=JobSpec(spec.lyric_revision_id,'yue2','yue2-3b-q8_0',10,42)
    job,_=queue.enqueue('agent-worker-1',spec);other,_=queue.enqueue('agent-worker-2',spec)
    monkeypatch.setenv('NEWSRS_AGENT_MUSIC_START_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_MUSIC_START_TOKEN',WRITE);monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE','local')
    monkeypatch.setattr('newsrs.music_api.runtime_for_model',lambda model:SimpleNamespace(model_id=model))
    monkeypatch.setattr('newsrs.music_api.license_for_model',lambda session,model:True)
    return db,engine,queue,job,other,ui,client()
def payload(api,job):
    context=api.get('/api/v1/music-start/context/'+job.id,headers=auth(READ));assert context.status_code==200
    value=context.json();return {'request_id':str(uuid4()),'job_id':job.id,'expected_sequence':value['sequence'],'model':value['model'],'preference_revision':value['preference_revision'],'ace_root_tag':value['ace_root_tag']}

def test_review_scopes_and_one_launch(tmp_path,monkeypatch):
    _,engine,queue,job,other,ui,api=setup(tmp_path,monkeypatch);launches=[];monkeypatch.setattr(start,'_launch',lambda receipt:launches.append(receipt))
    try:
        data=payload(api,job);url='/api/v1/music-start/requests'
        assert api.post(url,headers=auth(READ),json=data).status_code==403
        assert api.post(url,headers=auth(WRITE),json=data).json()['status']=='pending'
        assert api.post(url+'/'+data['request_id']+'/execute',headers=auth(WRITE)).status_code==409
        local='/api/v1/agent-music-start/requests/'+data['request_id']
        pending=ui.get(local);assert pending.status_code==200 and pending.json()['status']=='pending' and pending.headers['cache-control']=='private, no-store'
        assert ui.get('/api/v1/agent-music-start/requests/'+str(uuid4())).status_code==404
        assert ui.post(local+'/accept').json()['status']=='approved'
        assert ui.get(local).json()['status']=='approved'
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:api.post(url+'/'+data['request_id']+'/execute',headers=auth(WRITE)).json(),range(2)))
        assert len(launches)==1 and {x['status'] for x in results}<={'dispatching','launched'}
        receipt=api.get(url+'/'+data['request_id'],headers=auth(READ)).json()
        assert receipt['status']=='launched' and api.post(url+'/'+data['request_id']+'/execute',headers=auth(WRITE)).json()==receipt
        assert queue.get(job.id).status=='queued' and queue.get(other.id).status=='queued'
    finally:engine.dispose()

def test_stale_job_and_uncertain_launch(tmp_path,monkeypatch):
    _,engine,queue,job,other,ui,api=setup(tmp_path,monkeypatch)
    try:
        data=payload(api,job);url='/api/v1/music-start/requests'
        assert api.post(url,headers=auth(WRITE),json=data).json()['status']=='pending'
        queue.cancel(job.id)
        assert ui.post('/api/v1/agent-music-start/requests/'+data['request_id']+'/accept').status_code==409
        assert ui.put('/api/v1/agent-music-start/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        data=payload(api,other);assert api.post(url,headers=auth(WRITE),json=data).json()['status']=='approved'
        def lost(_):raise RuntimeError('unknown launch result')
        monkeypatch.setattr(start,'_launch',lost)
        receipt=api.post(url+'/'+data['request_id']+'/execute',headers=auth(WRITE)).json()
        assert receipt['status']=='uncertain' and api.post(url+'/'+data['request_id']+'/execute',headers=auth(WRITE)).json()==receipt
    finally:engine.dispose()

def test_restore_expires_pending_and_upgrades_old(tmp_path,monkeypatch):
    db,engine,queue,job,other,ui,api=setup(tmp_path,monkeypatch)
    try:
        data=payload(api,job);assert api.post('/api/v1/music-start/requests',headers=auth(WRITE),json=data).json()['status']=='pending'
        archive=tmp_path/'new.zip';create_backup(tmp_path,archive);dest=tmp_path/'new';restore_backup(archive,dest)
        with sqlite3.connect(dest/'newsrs.sqlite3') as c:assert c.execute('SELECT status FROM agent_music_start_requests').fetchone()==('expired',)
        engine.dispose()
        with sqlite3.connect(db) as c:
            c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('ALTER TABLE local_player_report DROP COLUMN buffering');c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0079_agent_model_verify'")
        old=tmp_path/'old.zip';create_backup(tmp_path,old,source_schema='0079_agent_model_verify');dest2=tmp_path/'old';restore_backup(old,dest2)
        with sqlite3.connect(dest2/'newsrs.sqlite3') as c:assert c.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
    finally:engine.dispose()

def test_real_mcp_launch_receipt_and_replay(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,queue,job,other,ui,api=setup(tmp_path,monkeypatch)
    assert ui.put('/api/v1/agent-music-start/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];marker=tmp_path/'launch-count';env=os.environ.copy();env['PYTHONPATH']=str(backend);env['NEWSRS_TEST_LAUNCH_MARKER']=str(marker)
    boot="import os; from types import SimpleNamespace; from pathlib import Path; import newsrs.music_api as a; import newsrs.agent_music_start as m; a.runtime_for_model=lambda model:SimpleNamespace(model_id=model); a.license_for_model=lambda session,model:True; m._launch=lambda r:Path(os.environ['NEWSRS_TEST_LAUNCH_MARKER']).open('a').write(r.job_id+'\\n'); import uvicorn; uvicorn.run('newsrs.agent_audio_api:app',host='127.0.0.1',port="+str(port)+",proxy_headers=False)"
    process=subprocess.Popen([sys.executable,'-c',boot],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/music-start/policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_MUSIC_START_READ_TOKEN':READ,'NEWSRS_AGENT_MUSIC_START_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'MUSIC_START_READ,MUSIC_START'})
        async def scenario():
            async with Client(params) as mcp:
                ctx=await mcp.call_tool('get_music_start_context',{'job_id':job.id});assert not ctx.is_error,ctx
                value=ctx.structured_content;data={'request_id':str(uuid4()),'job_id':job.id,'expected_sequence':value['sequence'],'model':value['model'],'preference_revision':value['preference_revision'],'ace_root_tag':value['ace_root_tag']}
                request=await mcp.call_tool('request_music_start',{'request':data});assert not request.is_error and request.structured_content['status']=='approved'
                done=await mcp.call_tool('execute_music_start',{'request_id':data['request_id']});assert not done.is_error and done.structured_content['status']=='launched'
                again=await mcp.call_tool('execute_music_start',{'request_id':data['request_id']});assert not again.is_error and again.structured_content==done.structured_content
                read=await mcp.call_tool('get_music_start_request',{'request_id':data['request_id']});assert not read.is_error and read.structured_content==done.structured_content
        asyncio.run(scenario())
        assert marker.read_text().splitlines()==[job.id] and queue.get(other.id).status=='queued'
    finally:process.terminate();process.wait(timeout=10);engine.dispose()

def test_launch_uses_target_and_does_not_inherit_agent_tokens(monkeypatch):
    from newsrs import agent_music_start
    calls=[]
    class Process:
        def wait(self):pass
    def spawn(argv,**kwargs):calls.append((argv,kwargs));return Process()
    monkeypatch.setattr(agent_music_start.subprocess,'Popen',spawn)
    monkeypatch.setenv('NEWSRS_AGENT_MUSIC_START_TOKEN','secret-test-token')
    monkeypatch.setenv('NEWSRS_MCP_ALLOWED_SCOPES','MUSIC_START')
    from uuid import uuid4
    stamp=time.time()
    receipt=agent_music_start.Receipt(id=str(uuid4()),job_id=str(uuid4()),expected_sequence=1,model='yue2-3b-q8_0',preference_revision=0,ace_root_tag=None,policy_revision=0,status='dispatching',created_at=stamp,expires_at=stamp+agent_music_start.TTL,started_at=stamp,deadline=stamp+60,resolved_at=None)
    agent_music_start._launch(receipt)
    argv,kwargs=calls[0]
    assert argv[argv.index('--target-job')+1]==receipt.job_id and argv[argv.index('--expected-sequence')+1]=='1'
    assert '--expected-preference-revision' in argv and 'NEWSRS_AGENT_MUSIC_START_TOKEN' not in kwargs['env'] and 'NEWSRS_MCP_ALLOWED_SCOPES' not in kwargs['env']

def test_real_mcp_dispatches_real_targeted_daemon_with_synthetic_engine(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,queue,job,other,ui,_=setup(tmp_path,monkeypatch)
    # Choose the second job to prove the daemon cannot fall back to the oldest.
    target,untouched=other,job
    assert ui.post('/api/v1/models/acknowledgment',json={'acknowledge':True}).status_code==200
    assert ui.put('/api/v1/agent-music-start/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    backend=Path(__file__).resolve().parents[1];wrapper=tmp_path/'synthetic-python';worker_error=tmp_path/'worker-error'
    source='''#!INTERPRETER
import argparse,os,sys,traceback,wave
from pathlib import Path
from contextlib import nullcontext
from newsrs import music_daemon as daemon,music_supervisor as supervisor
from newsrs.yue_worker import YueRuntime
assert sys.argv[1:3]==['-m','newsrs.music_daemon']
parser=argparse.ArgumentParser();parser.add_argument('--target-job');parser.add_argument('--expected-sequence',type=int);parser.add_argument('--not-after',type=float);parser.add_argument('--expected-preference-revision',type=int);parser.add_argument('--expected-ace-root')
args=parser.parse_args(sys.argv[3:])
assert not any(key.startswith(('NEWSRS_AGENT_','NEWSRS_MCP_')) for key in os.environ)
runtime=YueRuntime(Path('/unused'),Path('/unused'),Path('/unused'),{})
daemon.selected_runtime=lambda *args:runtime
supervisor.verified_files=lambda runtime:nullcontext({})
supervisor.verify_unchanged=lambda files:None
supervisor._gpu_free_mib=lambda:5000
class Done:
    class Process:
        def poll(self):return 0
    process=Process()
    def wait(self,_timeout):return 0
    def stop(self):pass
def synthetic_start(files,request,directory,*,worker_lock_fd):
    with wave.open(str(directory/'song.wav'),'wb') as out:
        out.setnchannels(2);out.setsampwidth(2);out.setframerate(48000);out.writeframes(b'\\x01\\x00\\x01\\x00'*100)
    return Done()
supervisor.start_verified=synthetic_start
try:
    code=daemon.main(args.target_job,args.expected_sequence,args.not_after,args.expected_preference_revision,args.expected_ace_root)
    if code:Path(os.environ['NEWSRS_TEST_WORKER_ERROR']).write_text('daemon exited '+str(code))
    sys.exit(code)
except BaseException:
    Path(os.environ['NEWSRS_TEST_WORKER_ERROR']).write_text(traceback.format_exc());raise
'''.replace('INTERPRETER',sys.executable)
    wrapper.write_text(source);wrapper.chmod(0o700)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_WORKER_ERROR=str(worker_error),NEWSRS_TEST_WRAPPER=str(wrapper))
    boot="import os,sys; from types import SimpleNamespace; import newsrs.music_api as a; import newsrs.agent_music_start as m; a.runtime_for_model=lambda model:SimpleNamespace(model_id=model); m.sys=SimpleNamespace(executable=os.environ['NEWSRS_TEST_WRAPPER'],platform=sys.platform); import uvicorn; uvicorn.run('newsrs.agent_audio_api:app',host='127.0.0.1',port="+str(port)+",proxy_headers=False)"
    proc=subprocess.Popen([sys.executable,'-c',boot],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if proc.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/music-start/policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_MUSIC_START_READ_TOKEN':READ,'NEWSRS_AGENT_MUSIC_START_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'MUSIC_START_READ,MUSIC_START'})
        async def scenario():
            async with Client(params) as mcp:
                result=await mcp.call_tool('get_music_start_context',{'job_id':target.id});assert not result.is_error,result
                ctx=result.structured_content
                data={'request_id':str(uuid4()),'job_id':target.id,'expected_sequence':ctx['sequence'],'model':ctx['model'],'preference_revision':ctx['preference_revision'],'ace_root_tag':ctx['ace_root_tag']}
                receipt=await mcp.call_tool('request_music_start',{'request':data});assert not receipt.is_error and receipt.structured_content['status']=='approved'
                launched=await mcp.call_tool('execute_music_start',{'request_id':data['request_id']});assert not launched.is_error and launched.structured_content['status']=='launched'
                for _ in range(200):
                    if queue.get(target.id).status in ('succeeded','failed','interrupted'):break
                    await asyncio.sleep(.05)
                assert queue.get(target.id).status=='succeeded',worker_error.read_text() if worker_error.exists() else 'worker did not finish'
                assert queue.get(untouched.id).status=='queued'
                again=await mcp.call_tool('execute_music_start',{'request_id':data['request_id']});assert not again.is_error and again.structured_content==launched.structured_content
                assert queue.get(untouched.id).status=='queued'
        asyncio.run(scenario())
        assert (tmp_path/'music-artifacts'/f'{target.id}.wav').is_file()
    finally:proc.terminate();proc.wait(timeout=10);engine.dispose()
