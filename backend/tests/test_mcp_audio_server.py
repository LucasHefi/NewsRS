import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4
import wave

import httpx
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError

from newsrs import mcp_audio_server as server
from newsrs import tracks
from newsrs.job_queue import JobSpec
from test_job_queue import fixture_queue

PLAYLIST_TOKEN = 'p' * 43
AUDIO_TOKEN = 'a' * 43
NEWS_TOKEN = 'n' * 43
LYRICS_TOKEN = 'l' * 43
JOBS_TOKEN = 'j' * 43
WRITE_TOKEN = 'w' * 43
NEWS_WRITE_TOKEN = 'q' * 43
LYRICS_WRITE_TOKEN = 'z' * 43
JOBS_WRITE_TOKEN = 'y' * 43
JOBS_CANCEL_TOKEN = 'x' * 43
TRACKS_TOKEN = 'k' * 43
TRACK_AUDIO_TOKEN = 'm' * 43
TRACKS_WRITE_TOKEN = 'v' * 43
TRACKS_REVIEW_TOKEN = 'e' * 43
PLAYBACK_READ_TOKEN = 'F' * 43
PLAYLIST_RULES_WRITE_TOKEN = 'H' * 43
STREAM_TOKEN = 's' * 43
STREAM_WRITE_TOKEN = 't' * 43
SCENES_TOKEN = 'h' * 43
SCENES_WRITE_TOKEN = 'i' * 43
PROMPTS_TOKEN = 'r' * 43
PROMPTS_WRITE_TOKEN = 'u' * 43
PROMPTS_PREVIEW_TOKEN = 'I' * 43
STYLES_TOKEN = '1' * 43
STYLES_WRITE_TOKEN = '2' * 43
JOBS_INPUT_TOKEN = '3' * 43
OBS_METRICS_TOKEN = '4' * 43
SETS_TOKEN = '5' * 43
SETS_WRITE_TOKEN = '6' * 43
SETS_PREVIEW_TOKEN = '7' * 43
TEXT_READ_TOKEN = '8' * 43
TEXT_INPUT_TOKEN = '9' * 43
TEXT_LOCAL_TOKEN = 'A' * 43
TEXT_CLOUD_TOKEN = 'B' * 43
TEXT_PLUGIN_TOKEN = 'C' * 43
TEXT_PLUGIN_READ_TOKEN = 'D' * 43
ID = '00000000-0000-0000-0000-000000000001'


def test_real_stdio_agent_text_generation_recovers_result(tmp_path, monkeypatch):
    _, engine, _, _, ordinary, _, article, _, manual_lyric = fixture_queue(tmp_path, monkeypatch)
    prompt = ordinary.post('/api/v1/prompts', json={'name':'Test prompt', 'instruction':'Vytvoř návrh'}).json()
    style = ordinary.post('/api/v1/music/styles', json={'id':str(uuid4()), 'name':'Test styl', 'instruction':'pop'}).json()
    creation_set = ordinary.post('/api/v1/creation-sets', json={'id':str(uuid4()), 'name':'Test sada',
        'prompt_revision_id':prompt['current']['id'], 'style_revision_id':style['id']}).json()
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1',0)); port = reservation.getsockname()[1]
    backend_dir = Path(__file__).resolve().parents[1]
    env = os.environ.copy(); env.update(NEWSRS_AGENT_TEXT_GENERATION_READ_TOKEN=TEXT_READ_TOKEN,
        NEWSRS_AGENT_TEXT_GENERATION_INPUT_TOKEN=TEXT_INPUT_TOKEN, NEWSRS_AGENT_TEXT_GENERATION_LOCAL_TOKEN=TEXT_LOCAL_TOKEN,
        NEWSRS_AGENT_TEXT_GENERATION_CLOUD_TOKEN=TEXT_CLOUD_TOKEN, NEWSRS_AGENT_TEXT_GENERATION_PLUGIN_TOKEN=TEXT_PLUGIN_TOKEN,
        NEWSRS_AGENT_TEXT_GENERATION_PLUGIN_READ_TOKEN=TEXT_PLUGIN_READ_TOKEN,
        NEWSRS_TEST_CALL_FILE=str(tmp_path/'calls.txt'))
    bootstrap = '''from pathlib import Path
import asyncio
import os
from types import SimpleNamespace
from newsrs import lyric_generation
from newsrs.llm_contract import ProviderResult
class Provider:
 async def generate(self, request):
  with Path(os.environ['NEWSRS_TEST_CALL_FILE']).open('a') as out: out.write('call\\n')
  await asyncio.sleep(1)
  return ProviderResult('Syntetická sloka', 'test-model')
lyric_generation.make_provider = lambda endpoint: Provider()
lyric_generation.CredentialStore = SimpleNamespace(system=lambda: SimpleNamespace(get=lambda provider: 'synthetic-key'))
lyric_generation.OpenAIProvider = lambda key: Provider()
lyric_generation.AnthropicProvider = lambda key: Provider()
manifest = SimpleNamespace(plugin_id='test-plugin', version='1.0.0', entrypoint_sha256='b'*64, permissions=['selected_text'])
lyric_generation.configured_plugins = lambda: [(manifest,'a'*64,Provider())]
lyric_generation.runtime_available = lambda: True
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    process = subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend_dir,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/text-generations',headers={'Authorization':'Bearer '+TEXT_READ_TOKEN}),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Test service did not start')
        options = {'NEWSRS_AGENT_TEXT_GENERATION_READ_TOKEN':TEXT_READ_TOKEN, 'NEWSRS_AGENT_TEXT_GENERATION_INPUT_TOKEN':TEXT_INPUT_TOKEN,
            'NEWSRS_AGENT_TEXT_GENERATION_LOCAL_TOKEN':TEXT_LOCAL_TOKEN, 'NEWSRS_AGENT_TEXT_GENERATION_CLOUD_TOKEN':TEXT_CLOUD_TOKEN,
            'NEWSRS_AGENT_TEXT_GENERATION_PLUGIN_TOKEN':TEXT_PLUGIN_TOKEN, 'NEWSRS_AGENT_AUDIO_PORT':str(port), 'PYTHONPATH':str(backend_dir),
            'NEWSRS_AGENT_TEXT_GENERATION_PLUGIN_READ_TOKEN':TEXT_PLUGIN_READ_TOKEN,
            'NEWSRS_MCP_ALLOWED_SCOPES':'TEXT_GENERATION_READ,TEXT_GENERATION_INPUT,TEXT_GENERATION_LOCAL,TEXT_GENERATION_CLOUD,TEXT_GENERATION_PLUGIN,TEXT_GENERATION_PLUGIN_READ'}
        params = StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],env=options,cwd=backend_dir)
        async def exercise():
            async with Client(params) as mcp:
                names={tool.name for tool in (await mcp.list_tools()).tools}
                assert {'start_local_text_generation','get_text_generation_by_request','get_text_generation_input','list_text_generations'} <= names
                data={'request_key':str(uuid4()),'article_id':article['id'],'article_revision_id':article['current_revision_id'],
                    'prompt_id':prompt['id'],'prompt_revision_id':prompt['current']['id'],'creation_set_revision_id':creation_set['id'],
                    'title':'Testovací píseň','model':'test-model','style':'jednorázový styl','endpoint':'http://127.0.0.1:11434',
                    'output_limit':100,'timeout_seconds':10}
                first=await mcp.call_tool('start_local_text_generation',{'request':data})
                assert not first.is_error, str(first.content)
                assert first.structured_content['status']=='completed' and first.structured_content['document_id']
                duplicate=await mcp.call_tool('start_local_text_generation',{'request':data})
                assert duplicate.structured_content['id']==first.structured_content['id']
                assert (await mcp.call_tool('start_local_text_generation',{'request':{**data,'style':'different'}})).is_error
                result=await mcp.call_tool('get_text_generation_by_request',{'request_key':data['request_key']})
                assert result.structured_content['id']==first.structured_content['id']
                by_id=await mcp.call_tool('get_text_generation',{'generation_id':first.structured_content['id']})
                assert not by_id.is_error and by_id.structured_content==result.structured_content
                details=await mcp.call_tool('get_text_generation_input',{'generation_id':result.structured_content['id']})
                assert details.structured_content['creation_set_revision_id']==creation_set['id']
                assert 'jednorázový styl' in details.structured_content['source_message']
                captured = await mcp.call_tool('get_lyric_generation_input', {'document_id':first.structured_content['document_id']})
                assert not captured.is_error and captured.structured_content['source_message'] == details.structured_content['source_message']
                assert captured.structured_content['creation_set_revision_id'] == creation_set['id']
                assert (await mcp.call_tool('get_lyric_generation_input', {'document_id':manual_lyric['id']})).is_error
                assert (await mcp.call_tool('get_lyric_generation_input', {'document_id':'../other'})).is_error
                url = f"http://127.0.0.1:{port}/api/v1/lyrics/{first.structured_content['document_id']}/generation-input"
                async with httpx.AsyncClient() as http:
                    denied = await http.get(url, headers={'Authorization':'Bearer '+TEXT_READ_TOKEN})
                    assert denied.status_code == 403 and 'jednorázový styl' not in denied.text
                    allowed = await http.get(url, headers={'Authorization':'Bearer '+TEXT_INPUT_TOKEN})
                    assert allowed.status_code == 200 and allowed.headers['cache-control'] == 'private, no-store'
                    missing = await http.get(f"http://127.0.0.1:{port}/api/v1/lyrics/{manual_lyric['id']}/generation-input", headers={'Authorization':'Bearer '+TEXT_INPUT_TOKEN})
                    assert missing.status_code == 404 and missing.headers['cache-control'] == 'private, no-store'
                assert (await mcp.call_tool('list_text_generations',{})).structured_content['items'][0]['id']==result.structured_content['id']
                cloud={key:value for key,value in data.items() if key!='endpoint'}
                cloud.update(provider='openai',confirm_external=False)
                assert (await mcp.call_tool('start_cloud_text_generation',{'request':cloud})).is_error
                plugin={key:value for key,value in data.items() if key!='endpoint'}
                plugin.update(plugin_id='test-plugin',plugin_version='1.0.0',manifest_sha256='a'*64,confirm_plugin=False)
                assert (await mcp.call_tool('start_plugin_text_generation',{'request':plugin})).is_error
                interrupted_data = {**data, 'request_key':str(uuid4()), 'title':'Přerušený přenos'}
                pending = asyncio.create_task(mcp.call_tool('start_local_text_generation', {'request':interrupted_data}))
                for _ in range(100):
                    if (tmp_path/'calls.txt').exists() and len((tmp_path/'calls.txt').read_text().splitlines()) >= 2: break
                    await asyncio.sleep(.05)
                else: raise AssertionError('Simulated provider did not start')
                pending.cancel()
                try: await pending
                except asyncio.CancelledError: pass
                recovered = None
                for _ in range(100):
                    recovered = await mcp.call_tool('get_text_generation_by_request', {'request_key':interrupted_data['request_key']})
                    if not recovered.is_error and recovered.structured_content['status'] in ('completed','interrupted','failed'): break
                    await asyncio.sleep(.05)
                assert recovered and not recovered.is_error and recovered.structured_content['status'] in ('completed','interrupted','failed')
                again = await mcp.call_tool('start_local_text_generation', {'request':interrupted_data})
                assert not again.is_error and again.structured_content['id'] == recovered.structured_content['id']
                cloud.update(request_key=str(uuid4()), confirm_external=True)
                cloud_result = await mcp.call_tool('start_cloud_text_generation', {'request':cloud})
                assert not cloud_result.is_error and cloud_result.structured_content['status'] == 'completed'
                cloud.update(request_key=str(uuid4()), provider='anthropic')
                assert (await mcp.call_tool('start_cloud_text_generation', {'request':cloud})).structured_content['status'] == 'completed'
                catalog = await mcp.call_tool('list_text_generation_plugins', {})
                assert not catalog.is_error and catalog.structured_content['plugins'][0]['plugin_id'] == 'test-plugin'
                plugin.update(request_key=str(uuid4()), confirm_plugin=True)
                plugin_result = await mcp.call_tool('start_plugin_text_generation', {'request':plugin})
                assert not plugin_result.is_error and plugin_result.structured_content['status'] == 'completed'
        asyncio.run(exercise())
        assert (tmp_path/'calls.txt').read_text().splitlines()==['call','call','call','call','call']
        assert any(item['current']['body'] == 'Syntetická sloka' and item['current']['status'] == 'draft'
                   for item in ordinary.get('/api/v1/lyrics').json())
    finally:
        process.terminate(); stdout,stderr=process.communicate(timeout=10); engine.dispose()
    assert all(token not in stdout+stderr for token in (TEXT_READ_TOKEN,TEXT_INPUT_TOKEN,TEXT_LOCAL_TOKEN,TEXT_CLOUD_TOKEN,TEXT_PLUGIN_TOKEN,TEXT_PLUGIN_READ_TOKEN))


def test_real_stdio_prompt_creation_and_revision(tmp_path, monkeypatch):
    from newsrs.migrate import upgrade_database
    from datetime import datetime, timezone
    import sqlite3
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        stamp = datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')
        db.execute("INSERT INTO obs_metric_samples(observed_at,segment,state,fps,cpu_percent) VALUES (?,?,?,?,?)",
                   (stamp, str(uuid4()), 'active', 60, 20))
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
    backend_dir = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.update(NEWSRS_DATA_DIR=str(tmp_path), NEWSRS_AGENT_PROMPTS_TOKEN=PROMPTS_TOKEN,
               NEWSRS_AGENT_PROMPTS_WRITE_TOKEN=PROMPTS_WRITE_TOKEN,
               NEWSRS_AGENT_MUSIC_STYLES_TOKEN=STYLES_TOKEN, NEWSRS_AGENT_MUSIC_STYLES_WRITE_TOKEN=STYLES_WRITE_TOKEN,
               NEWSRS_AGENT_OBS_METRICS_TOKEN=OBS_METRICS_TOKEN, NEWSRS_AGENT_CREATION_SETS_TOKEN=SETS_TOKEN,
               NEWSRS_AGENT_CREATION_SETS_WRITE_TOKEN=SETS_WRITE_TOKEN, NEWSRS_AGENT_CREATION_SETS_PREVIEW_TOKEN=SETS_PREVIEW_TOKEN)
    process = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--port', str(port)],
                               cwd=backend_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/prompts', headers={'Authorization': 'Bearer ' + PROMPTS_TOKEN}), timeout=1): pass
                break
            except URLError: time.sleep(0.05)
        else: raise AssertionError('Test service did not start')
        options = {'NEWSRS_AGENT_PROMPTS_TOKEN': PROMPTS_TOKEN, 'NEWSRS_AGENT_PROMPTS_WRITE_TOKEN': PROMPTS_WRITE_TOKEN,
                   'NEWSRS_AGENT_MUSIC_STYLES_TOKEN':STYLES_TOKEN, 'NEWSRS_AGENT_MUSIC_STYLES_WRITE_TOKEN':STYLES_WRITE_TOKEN,
                   'NEWSRS_AGENT_OBS_METRICS_TOKEN': OBS_METRICS_TOKEN,
                   'NEWSRS_AGENT_CREATION_SETS_TOKEN':SETS_TOKEN, 'NEWSRS_AGENT_CREATION_SETS_WRITE_TOKEN':SETS_WRITE_TOKEN,
                   'NEWSRS_AGENT_CREATION_SETS_PREVIEW_TOKEN':SETS_PREVIEW_TOKEN,
                   'NEWSRS_AGENT_AUDIO_PORT': str(port), 'NEWSRS_MCP_ALLOWED_SCOPES': 'PROMPTS,PROMPTS_WRITE,MUSIC_STYLES,MUSIC_STYLES_WRITE,OBS_METRICS,CREATION_SETS,CREATION_SETS_WRITE,CREATION_SETS_PREVIEW',
                   'PYTHONPATH': str(backend_dir)}
        params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options, cwd=backend_dir)
        async def exercise():
            async with Client(params) as mcp:
                names = {tool.name for tool in (await mcp.list_tools()).tools}
                assert {'create_prompt', 'revise_prompt', 'get_prompt', 'list_prompt_revisions'} <= names
                identifier = str(uuid4()); args = {'prompt_id': identifier, 'prompt': {'name':'MCP', 'instruction':'První'}}
                first = await mcp.call_tool('create_prompt', args)
                assert not first.is_error and first.structured_content['id'] == identifier
                assert (await mcp.call_tool('create_prompt', args)).is_error
                old_id = first.structured_content['current']['id']
                revision = {'prompt_id': identifier, 'revision': {'expected_revision_id': old_id, 'instruction':'Druhá'}}
                changed = await mcp.call_tool('revise_prompt', revision)
                assert not changed.is_error and changed.structured_content['current']['sequence'] == 2
                assert (await mcp.call_tool('revise_prompt', revision)).is_error
                detail = await mcp.call_tool('get_prompt', {'prompt_id': identifier})
                assert detail.structured_content['current']['instruction'] == 'Druhá'
                history = await mcp.call_tool('list_prompt_revisions', {'prompt_id': identifier})
                assert [row['instruction'] for row in history.structured_content['items']] == ['Druhá', 'První']
                context = await mcp.call_tool('get_prompt_metadata_context', {'prompt_id':identifier})
                assert not context.is_error and context.structured_content['version'] == 0
                metadata_id = str(uuid4())
                metadata = {'prompt_id':identifier, 'request':{'request_id':metadata_id,'expected_revision_id':changed.structured_content['current']['id'],'expected_version':0,'name':'MCP přejmenovaný','enabled':True}}
                saved = await mcp.call_tool('update_prompt_metadata',metadata)
                assert not saved.is_error and saved.structured_content['result_version'] == 1
                assert (await mcp.call_tool('update_prompt_metadata',metadata)).structured_content == saved.structured_content
                assert (await mcp.call_tool('get_prompt_metadata_request',{'request_id':metadata_id})).structured_content == saved.structured_content
                assert (await mcp.call_tool('update_prompt_metadata',{**metadata,'request':{**metadata['request'],'request_id':str(uuid4())}})).is_error
                style_id = str(uuid4()); content = {'id':style_id, 'name':'Styl', 'description':'Test', 'instruction':'ambient', 'enabled':True}
                style = await mcp.call_tool('create_music_style', {'style':content})
                assert not style.is_error, str(style.content)
                original = style.structured_content
                assert original['style_id'] == style_id and original['sequence'] == 1
                assert (await mcp.call_tool('create_music_style', {'style':content})).is_error
                listing = await mcp.call_tool('list_music_styles', {'limit': 1})
                assert listing.structured_content['items'][0]['id'] == original['id']
                update = {'style_id':style_id, 'style':{'name':'Styl 2', 'description':'Test', 'instruction':'pop',
                           'enabled':False, 'expected_revision_id':original['id']}}
                assert (await mcp.call_tool('update_music_style', {'style_id':style_id, 'style':{'name':'incomplete', 'instruction':'x', 'expected_revision_id':original['id']}})).is_error
                changed_style = await mcp.call_tool('update_music_style', update)
                assert not changed_style.is_error and changed_style.structured_content['sequence'] == 2
                paused_styles=await mcp.call_tool('list_music_styles',{'q':'sTyL','enabled':False})
                assert not paused_styles.is_error and [item['style_id'] for item in paused_styles.structured_content['items']]==[style_id]
                assert (await mcp.call_tool('list_music_styles',{'q':'sTyL','enabled':True})).structured_content['items']==[]
                assert (await mcp.call_tool('list_music_styles',{'enabled':'false'})).is_error
                assert (await mcp.call_tool('update_music_style', update)).is_error
                old_style = await mcp.call_tool('get_music_style_revision', {'revision_id':original['id']})
                assert old_style.structured_content['instruction'] == 'ambient'
                revisions = await mcp.call_tool('list_music_style_revisions', {'style_id':style_id})
                assert [row['instruction'] for row in revisions.structured_content['items']] == ['pop', 'ambient']
                copy_id = str(uuid4())
                copy = await mcp.call_tool('duplicate_music_style', {'style_id':style_id, 'duplicate':{'id':copy_id, 'name':'Kopie', 'expected_revision_id':changed_style.structured_content['id']}})
                assert not copy.is_error and set(copy.structured_content) == {'id', 'style_id', 'sequence'}
                copy_read = await mcp.call_tool('get_music_style', {'style_id':copy_id})
                assert copy_read.structured_content['id'] == copy.structured_content['id'] and copy_read.structured_content['enabled'] and copy_read.structured_content['instruction'] == 'pop'
                request_revision = str(uuid4())
                recoverable = {'style_id':copy_id, 'style':{'name':'Kopie', 'description':'Test', 'instruction':'pop',
                    'enabled':True, 'expected_revision_id':copy_read.structured_content['id'], 'request_revision_id':request_revision}}
                saved = await mcp.call_tool('update_music_style', recoverable)
                assert not saved.is_error and saved.structured_content['id'] == request_revision
                assert (await mcp.call_tool('update_music_style', recoverable)).structured_content == saved.structured_content
                recovered = await mcp.call_tool('get_music_style_revision', {'revision_id':request_revision})
                assert recovered.structured_content['id'] == request_revision
                assert (await mcp.call_tool('update_music_style', {**recoverable, 'style':{**recoverable['style'], 'instruction':'different'}})).is_error
                metrics = await mcp.call_tool('get_obs_metrics', {'minutes':60, 'bucket_seconds':60})
                assert not metrics.is_error and metrics.structured_content['samples'][0]['fps'] == 60
                assert metrics.structured_content['samples'][0]['bitrate_kbps'] is None
                set_id = str(uuid4()); set_data = {'id':set_id, 'name':'Sada', 'prompt_revision_id':changed.structured_content['current']['id'], 'style_revision_id':request_revision}
                created_set = await mcp.call_tool('create_creation_set', {'data':set_data})
                assert not created_set.is_error, str(created_set.content)
                assert set(created_set.structured_content) == {'id','set_id','sequence'}
                assert (await mcp.call_tool('create_creation_set', {'data':set_data})).is_error
                listed_set = await mcp.call_tool('list_creation_sets', {})
                assert listed_set.structured_content['items'][0]['set_id'] == set_id
                prepared = await mcp.call_tool('prepare_creation_set', {'set_id':set_id,'expected_revision_id':created_set.structured_content['id']})
                assert not prepared.is_error and prepared.structured_content['prompt']['instruction'] == 'Druhá' and prepared.structured_content['style']['instruction'] == 'pop'
                fetched = await mcp.call_tool('get_creation_set', {'set_id':set_id})
                set_update = {key:value for key,value in fetched.structured_content.items() if key not in {'id','set_id','sequence','created_at'}}
                set_update.update(enabled=False, expected_revision_id=created_set.structured_content['id'])
                updated_set = await mcp.call_tool('update_creation_set', {'set_id':set_id,'data':set_update})
                assert not updated_set.is_error and updated_set.structured_content['sequence'] == 2
                archived=await mcp.call_tool('list_creation_sets',{'q':'sAd','enabled':False})
                assert not archived.is_error and [item['set_id'] for item in archived.structured_content['items']]==[set_id]
                active=await mcp.call_tool('list_creation_sets',{'q':'sAd','enabled':True})
                assert not active.is_error and active.structured_content['items']==[]
                assert (await mcp.call_tool('list_creation_sets',{'enabled':'false'})).is_error
                assert (await mcp.call_tool('prepare_creation_set', {'set_id':set_id,'expected_revision_id':updated_set.structured_content['id']})).is_error
                assert (await mcp.call_tool('update_creation_set', {'set_id':set_id,'data':set_update})).is_error
                history_set = await mcp.call_tool('list_creation_set_revisions', {'set_id':set_id})
                assert [item['sequence'] for item in history_set.structured_content['items']] == [2,1]
                assert (await mcp.call_tool('get_creation_set_revision', {'revision_id':created_set.structured_content['id']})).structured_content['enabled'] is True
                set_copy = await mcp.call_tool('duplicate_creation_set', {'set_id':set_id,'data':{'id':str(uuid4()),'name':'Kopie sady','expected_revision_id':updated_set.structured_content['id']}})
                assert not set_copy.is_error and set_copy.structured_content['sequence'] == 1
                set_revision = str(uuid4())
                recoverable_set = {**set_update, 'expected_revision_id':updated_set.structured_content['id'], 'request_revision_id':set_revision}
                set_request = {'set_id':set_id, 'data':recoverable_set}
                set_saved = await mcp.call_tool('update_creation_set', set_request)
                assert not set_saved.is_error and set_saved.structured_content['id'] == set_revision
                assert (await mcp.call_tool('update_creation_set', set_request)).structured_content == set_saved.structured_content
                assert (await mcp.call_tool('get_creation_set_revision', {'revision_id':set_revision})).structured_content['id'] == set_revision
                assert (await mcp.call_tool('update_creation_set', {'set_id':set_id, 'data':{**recoverable_set, 'name':'different'}})).is_error
                original_prompt = changed.structured_content['current']['id']
                revision_id = str(uuid4())
                recoverable_prompt = {'prompt_id':identifier, 'revision':{'expected_revision_id':original_prompt,
                    'instruction':'Třetí', 'request_revision_id':revision_id}}
                saved_prompt = await mcp.call_tool('revise_prompt_recoverable', recoverable_prompt)
                assert not saved_prompt.is_error and saved_prompt.structured_content['id'] == revision_id
                assert (await mcp.call_tool('revise_prompt_recoverable', recoverable_prompt)).structured_content == saved_prompt.structured_content
                assert (await mcp.call_tool('get_prompt_revision', {'prompt_id':identifier,'revision_id':revision_id})).structured_content == saved_prompt.structured_content
                assert (await mcp.call_tool('revise_prompt_recoverable', {**recoverable_prompt,'revision':{**recoverable_prompt['revision'],'instruction':'jiný text'}})).is_error
            read_options = {**options, 'NEWSRS_MCP_ALLOWED_SCOPES':'MUSIC_STYLES'}
            read_params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=read_options, cwd=backend_dir)
            async with Client(read_params) as reader:
                assert 'create_music_style' not in {tool.name for tool in (await reader.list_tools()).tools}
                assert (await reader.call_tool('create_music_style', {'style':content})).is_error
                assert not (await reader.call_tool('get_music_style', {'style_id':style_id})).is_error
        asyncio.run(exercise())
    finally:
        process.terminate(); stdout, stderr = process.communicate(timeout=10)
    assert all(token not in stdout + stderr for token in (PROMPTS_TOKEN, PROMPTS_WRITE_TOKEN, STYLES_TOKEN, STYLES_WRITE_TOKEN, OBS_METRICS_TOKEN, SETS_TOKEN, SETS_WRITE_TOKEN, SETS_PREVIEW_TOKEN))


def test_prompt_history_refuses_response_for_different_prompt(monkeypatch):
    from datetime import datetime, timezone
    other = server.AgentPromptRevision(id=ID, prompt_id=str(uuid4()), sequence=1,
        instruction='Syntetický prompt', origin='local', created_at=datetime.now(timezone.utc))
    monkeypatch.setattr(server, '_json_response', lambda *_args: [other])
    with pytest.raises(ToolError, match='Historie neodpovídá'):
        server.list_prompt_revisions(ID)


def test_invalid_inputs_and_response_do_not_leak_tokens(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    with pytest.raises(ToolError): server.audio_read_chunk('../etc/passwd')
    with pytest.raises(ToolError): server.audio_read_chunk(ID, offset=1)
    real_client = httpx.Client
    seen = []
    def handler(request):
        seen.append(request.url)
        return httpx.Response(302, headers={'Location': 'http://example.org/private?token=' + AUDIO_TOKEN})
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError) as error: server.audio_read_chunk(ID)
    assert AUDIO_TOKEN not in str(error.value) and len(seen) == 1 and seen[0].host == '127.0.0.1'


def test_agent_news_write_never_retries_or_leaks_token(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_WRITE_TOKEN', NEWS_WRITE_TOKEN)
    real_client = httpx.Client
    seen = []
    def handler(request):
        seen.append(request)
        raise httpx.ReadTimeout('secret ' + NEWS_WRITE_TOKEN, request=request)
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError) as error:
        server.decide_article(ID, 'selected', ID, 0)
    assert len(seen) == 1 and seen[0].url.host == '127.0.0.1'
    assert NEWS_WRITE_TOKEN not in str(error.value) and 'ověřte aktuální stav' in str(error.value)


def test_scene_write_never_retries_or_leaks_content(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_SCENES_WRITE_TOKEN', SCENES_WRITE_TOKEN)
    real_client = httpx.Client; calls = []
    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout('secret ' + SCENES_WRITE_TOKEN, request=request)
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    scene = server.AgentSceneCreate.model_validate({'name': 'Soukromý název', 'items': [], 'overlays': [],
        'text_layers': [], 'transition': 'cut', 'confirmed': True})
    with pytest.raises(ToolError) as error:
        server.create_scene(ID, scene)
    assert len(calls) == 1 and calls[0].method == 'POST'
    assert SCENES_WRITE_TOKEN not in str(error.value) and 'Soukromý název' not in str(error.value)


def test_scene_history_rejects_other_scene_in_response(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_SCENES_TOKEN', SCENES_TOKEN)
    real_client = httpx.Client
    def handler(request):
        return httpx.Response(200, json=[{'scene_id': str(uuid4()), 'sequence': 1, 'name': 'Jiná',
                                         'created_at': '2026-11-06T00:00:00Z', 'origin': 'agent'}])
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError):
        server.list_scene_revisions(ID)


def test_agent_lyric_write_does_not_retry_or_leak(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_LYRICS_WRITE_TOKEN', LYRICS_WRITE_TOKEN)
    real_client = httpx.Client; calls = []
    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout('secret ' + LYRICS_WRITE_TOKEN, request=request)
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError) as error:
        server.create_lyric_draft(ID, ID, 'Název', 'Citlivý text', str(uuid4()))
    assert len(calls) == 1 and calls[0].method == 'POST'
    assert LYRICS_WRITE_TOKEN not in str(error.value) and 'Citlivý text' not in str(error.value)


def test_agent_job_write_does_not_retry_or_leak(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_WRITE_TOKEN', JOBS_WRITE_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_CANCEL_TOKEN', JOBS_CANCEL_TOKEN)
    real_client = httpx.Client; calls = []
    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout('secret ' + JOBS_WRITE_TOKEN, request=request)
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    request = server.MusicRequest(request_key=ID, lyric_document_id=ID, lyric_revision_id=ID, style='Soukromý styl')
    with pytest.raises(ToolError) as error: server.enqueue_music_job(request)
    assert len(calls)==1 and JOBS_WRITE_TOKEN not in str(error.value) and 'Soukromý styl' not in str(error.value)
    with pytest.raises(ToolError) as error: server.cancel_music_job(ID, 'queued', 1)
    assert len(calls)==2 and JOBS_CANCEL_TOKEN not in str(error.value)
    with pytest.raises(ToolError) as error: server.retry_music_job(ID, str(uuid4()), 'failed', 2)
    assert len(calls)==3 and JOBS_WRITE_TOKEN not in str(error.value)


def test_agent_job_mcp_rejects_inconsistent_service_results(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_WRITE_TOKEN', JOBS_WRITE_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_CANCEL_TOKEN', JOBS_CANCEL_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN', JOBS_TOKEN)
    real_client=httpx.Client
    request=server.MusicRequest(request_key=ID,lyric_document_id=ID,lyric_revision_id=ID)
    responses=[
        ('enqueue', {'job_id':ID,'status':'queued','created':False,'worker_started':True,'worker_mode':'local'}),
        ('enqueue', {'job_id':ID,'status':'queued','created':True,'worker_started':True,'worker_mode':'external'}),
        ('enqueue', {'job_id':'../bad','status':'queued','created':True,'worker_started':False,'worker_mode':'external'}),
        ('cancel', {'job_id':ID,'status':'cancelled','sequence':1,'changed':True}),
        ('cancel', {'job_id':ID,'status':'cancel_requested','sequence':2,'changed':True}),
        ('cancel', {'job_id':ID,'status':'cancelled','sequence':2,'changed':False}),
        ('retry', {'parent_job_id':str(uuid4()),'job_id':str(uuid4()),'status':'queued','created':True,'worker_started':False,'worker_mode':'external'}),
        ('context', {'job_id':str(uuid4()),'status':'queued','sequence':1}),
    ]
    for action, body in responses:
        def handler(_): return httpx.Response(200,json=body)
        monkeypatch.setattr(server.httpx,'Client',lambda **kwargs:real_client(transport=httpx.MockTransport(handler),**kwargs))
        with pytest.raises(ToolError):
            if action=='enqueue': server.enqueue_music_job(request)
            elif action=='cancel': server.cancel_music_job(ID,'queued',1)
            elif action=='retry': server.retry_music_job(ID,str(uuid4()),'failed',2)
            else: server.get_job_control_context(ID)


def test_agent_track_decision_does_not_retry_or_accept_wrong_result(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_WRITE_TOKEN', TRACKS_WRITE_TOKEN)
    real_client=httpx.Client;calls=[]
    def timeout(request):
        calls.append(request)
        raise httpx.ReadTimeout('secret '+TRACKS_WRITE_TOKEN,request=request)
    monkeypatch.setattr(server.httpx,'Client',lambda **kwargs:real_client(transport=httpx.MockTransport(timeout),**kwargs))
    with pytest.raises(ToolError) as error:server.decide_track(ID,'approved',0,'a'*64)
    assert len(calls)==1 and TRACKS_WRITE_TOKEN not in str(error.value)
    cases=[{'artifact_id':ID,'sequence':1,'decision':'approved','playlist_result':'not_applicable'},
           {'artifact_id':str(uuid4()),'sequence':1,'decision':'approved','playlist_result':'added'},
           {'artifact_id':ID,'sequence':2,'decision':'approved','playlist_result':'added'},
           {'artifact_id':ID,'sequence':1,'decision':'rejected','playlist_result':'not_applicable'}]
    for body in cases:
        def handler(_):return httpx.Response(200,json=body)
        monkeypatch.setattr(server.httpx,'Client',lambda **kwargs:real_client(transport=httpx.MockTransport(handler),**kwargs))
        with pytest.raises(ToolError):server.decide_track(ID,'approved',0,'a'*64)


def test_news_response_limits_and_validation_do_not_leak_secrets(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', NEWS_TOKEN)
    real_client = httpx.Client
    for response in (httpx.Response(200, json={'items': 'wrong'}),
                     httpx.Response(200, content=b'[' + b' ' * (server.MAX_JSON + 1) + b']'),
                     httpx.Response(302, headers={'Location': 'http://example.org/?token=' + NEWS_TOKEN})):
        seen = []
        def handler(request):
            seen.append(request.url)
            return response
        monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
        with pytest.raises(ToolError) as error:
            server.list_articles(query='zpráva & token=not-a-token')
        assert NEWS_TOKEN not in str(error.value) and len(seen) == 1 and seen[0].host == '127.0.0.1'
        assert seen[0].params['q'] == 'zpráva & token=not-a-token'


def test_playlist_write_does_not_retry_or_leak_token_on_uncertain_result(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', WRITE_TOKEN)
    real_client = httpx.Client
    seen = []
    def handler(request):
        seen.append(request)
        raise httpx.ReadTimeout('secret ' + WRITE_TOKEN, request=request)
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError) as error:
        server.playlist_add(ID, 0)
    assert len(seen) == 1 and seen[0].method == 'POST' and seen[0].url.host == '127.0.0.1'
    assert WRITE_TOKEN not in str(error.value) and 'ověřte aktuální stav' in str(error.value)
    with pytest.raises(ToolError): server.playlist_add('../bad', 0)
    assert len(seen) == 1


def test_playlist_write_rejects_malformed_response_without_echo(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', WRITE_TOKEN)
    real_client = httpx.Client
    for body in ({'revision': True, 'changed': True}, {'revision': 1, 'changed': 'true'},
                 {'revision': 1, 'changed': True, 'secret': WRITE_TOKEN}):
        def handler(_): return httpx.Response(200, json=body)
        monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
        with pytest.raises(ToolError) as error:
            server.playlist_add(ID, 0)
        assert WRITE_TOKEN not in str(error.value) and 'ověřte aktuální stav' in str(error.value)


def test_bad_range_or_changed_hash_are_rejected(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    real_client = httpx.Client
    digest = 'd' * 64
    def handler(request):
        assert request.headers['range'] == 'bytes=1-2'
        return httpx.Response(206, headers={'content-range': 'bytes 1-2/4', 'content-length': '2', 'etag': '"' + digest + '"'}, content=b'xx')
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError): server.audio_read_chunk(ID, offset=1, length=2, expected_sha256='e' * 64)


def test_incomplete_or_wrong_range_from_local_service_is_rejected(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    real_client = httpx.Client
    digest = 'd' * 64
    cases = [
        (200, {'content-range': 'bytes 0-1/4', 'content-length': '2', 'etag': '"' + digest + '"'}, b'xx'),
        (206, {'content-range': 'bytes 1-2/4', 'content-length': '2', 'etag': '"' + digest + '"'}, b'xx'),
        (206, {'content-range': 'bytes 0-1/4', 'content-length': '2', 'etag': '"' + digest + '"'}, b'x'),
        (206, {'content-range': 'bytes 0-1/4', 'content-length': '2', 'etag': '"' + digest + '"'}, b'xxx'),
        (206, {'content-range': 'bytes 0-1/4', 'content-length': '2', 'etag': '"' + digest + '"', 'content-encoding': 'gzip'}, b'xx'),
    ]
    for status, headers, body in cases:
        def handler(_): return httpx.Response(status, headers=headers, stream=httpx.ByteStream(body))
        monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
        with pytest.raises(ToolError): server.audio_read_chunk(ID, length=2)


def test_verified_audio_cache_reuses_hash_and_invalidates_after_same_size_edit(tmp_path, monkeypatch):
    from test_playlist import make_track
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'cache-audio')
    assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    entry = client.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()['entries'][0]['id']
    with tracks._verified_lock: tracks._verified_files.clear()
    actual_hash = hashlib.sha256; calls = []
    def count_hash():
        calls.append(1)
        return actual_hash()
    monkeypatch.setattr(tracks, 'sha256', count_hash)
    url = f'/api/v1/playlist/entries/{entry}/audio'
    assert client.get(url, headers={'Range': 'bytes=0-7'}).status_code == 206
    assert client.get(url, headers={'Range': 'bytes=8-15'}).status_code == 206
    assert len(calls) == 1
    path = tmp_path / 'music-artifacts' / f'{track}.wav'; old = path.stat()
    with path.open('r+b') as file:
        file.seek(-1, 2); value = file.read(1); file.seek(-1, 2); file.write(bytes([value[0] ^ 1]))
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert client.get(url, headers={'Range': 'bytes=0-7'}).status_code == 409
    assert len(calls) == 2
    engine.dispose()


def test_real_stdio_mcp_music_queue_with_simulated_runtime(tmp_path, monkeypatch):
    _, engine, queue, _, ordinary, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    style = ordinary.post('/api/v1/music/styles', json={'id':str(uuid4()), 'name':'Test', 'instruction':'původní'}).json()
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
    env = os.environ.copy(); env.update(NEWSRS_AGENT_JOBS_TOKEN=JOBS_TOKEN,
        NEWSRS_AGENT_JOBS_WRITE_TOKEN=JOBS_WRITE_TOKEN, NEWSRS_AGENT_JOBS_CANCEL_TOKEN=JOBS_CANCEL_TOKEN, NEWSRS_AGENT_JOBS_INPUT_TOKEN=JOBS_INPUT_TOKEN,
        NEWSRS_MUSIC_WORKER_MODE='external')
    backend_dir = Path(__file__).resolve().parents[1]
    # Only this disposable test process simulates a verified model and accepted
    # terms. It exercises the actual agent API, queue, and stdio MCP protocol.
    bootstrap = '''from contextlib import nullcontext
from types import SimpleNamespace
from newsrs import music_api
music_api.license_for_model = lambda session, model: True
music_api.runtime_for_model = lambda model: SimpleNamespace(model_id=model)
music_api.verified_runtime = lambda runtime: nullcontext()
from newsrs.agent_audio_api import app
import sys, uvicorn
uvicorn.run(app, host='127.0.0.1', port=int(sys.argv[1]), proxy_headers=False, access_log=False)
'''
    process = subprocess.Popen([sys.executable, '-c', bootstrap, str(port)], cwd=backend_dir,
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/jobs', headers={'Authorization': 'Bearer ' + JOBS_TOKEN}), timeout=1): pass
                break
            except URLError: time.sleep(0.05)
        else: raise AssertionError('Test service did not start')
        options = {'NEWSRS_AGENT_JOBS_TOKEN': JOBS_TOKEN, 'NEWSRS_AGENT_JOBS_WRITE_TOKEN': JOBS_WRITE_TOKEN,
                   'NEWSRS_AGENT_JOBS_CANCEL_TOKEN': JOBS_CANCEL_TOKEN, 'NEWSRS_AGENT_JOBS_INPUT_TOKEN': JOBS_INPUT_TOKEN, 'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}
        options['NEWSRS_MCP_ALLOWED_SCOPES'] = 'JOBS,JOBS_WRITE,JOBS_CANCEL,JOBS_INPUT'
        params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options, cwd=backend_dir)
        async def exercise():
            async with Client(params) as mcp:
                tools = {t.name:t for t in (await mcp.list_tools()).tools}
                assert 'list_feeds' not in tools and 'playlist_remove' not in tools
                assert tools['get_job_control_context'].annotations.read_only_hint is True
                assert tools['get_music_job_event'].annotations.read_only_hint is True
                assert tools['get_music_job_cancellation'].annotations.read_only_hint is True
                assert tools['cancel_music_job_recoverable'].annotations.destructive_hint is True
                assert tools['get_music_job_by_request'].annotations.read_only_hint is True
                assert tools['enqueue_music_job'].annotations.read_only_hint is False
                assert tools['cancel_music_job'].annotations.destructive_hint is True
                args={'request':{'request_key':str(uuid4()),'lyric_document_id':lyric['id'],
                                 'lyric_revision_id':lyric['current']['id'],'model':'yue2-3b-q8_0',
                                 'style':'fiktivní','style_revision_id':style['id'],'duration_seconds':10,'steps':8}}
                first=await mcp.call_tool('enqueue_music_job',args)
                assert not first.is_error and first.structured_content['created']
                job_id=first.structured_content['job_id']
                job_input = await mcp.call_tool('get_music_job_input', {'job_id':job_id})
                assert not job_input.is_error and job_input.structured_content['style'] == 'fiktivní'
                assert job_input.structured_content['style_revision_id'] == style['id']
                queued = await mcp.call_tool('list_jobs', {'status':'queued', 'lyric_document_id':lyric['id']})
                assert not queued.is_error and [job['id'] for job in queued.structured_content['items']] == [job_id]
                assert (await mcp.call_tool('list_jobs', {'status':'failed'})).structured_content['items'] == []
                assert (await mcp.call_tool('list_jobs', {'lyric_document_id':'invalid'})).is_error
                assert not (await mcp.call_tool('enqueue_music_job',args)).structured_content['created']
                assert (await mcp.call_tool('enqueue_music_job',{'request':{**args['request'],'seed':43}})).is_error
                assert (await mcp.call_tool('get_job',{'job_id':job_id})).structured_content['queue_origin']=='agent'
                lookup=await mcp.call_tool('get_music_job_by_request',{'request_key':args['request']['request_key']})
                assert not lookup.is_error and lookup.structured_content['request_key']==args['request']['request_key'] and lookup.structured_content['job']['id']==job_id
                assert (await mcp.call_tool('get_music_job_by_request',{'request_key':str(uuid4())})).is_error
                assert (await mcp.call_tool('get_music_job_by_request',{'request_key':'bad'})).is_error
                context=(await mcp.call_tool('get_job_control_context',{'job_id':job_id})).structured_content
                assert context=={'job_id':job_id,'status':'queued','sequence':1}
                cancel={'job_id':job_id,'expected_status':context['status'],'expected_sequence':context['sequence']}
                result=await mcp.call_tool('cancel_music_job',cancel)
                assert not result.is_error and result.structured_content=={'job_id':job_id,'status':'cancelled','sequence':2,'changed':True}
                event=await mcp.call_tool('get_music_job_event',{'job_id':job_id,'sequence':2})
                assert not event.is_error and event.structured_content=={'job_id':job_id,'sequence':2,'event':'cancelled','agent_origin':True}
                assert (await mcp.call_tool('get_music_job_event',{'job_id':job_id,'sequence':3})).is_error
                assert (await mcp.call_tool('list_jobs', {'status':'queued'})).structured_content['items'] == []
                assert [job['id'] for job in (await mcp.call_tool('list_jobs', {'status':'cancelled', 'lyric_document_id':lyric['id']})).structured_content['items']] == [job_id]
                assert (await mcp.call_tool('cancel_music_job',cancel)).is_error
                recover_job=(await mcp.call_tool('enqueue_music_job',{'request':{**args['request'],'request_key':str(uuid4())}})).structured_content['job_id']
                recover={'request_key':str(uuid4()),'job_id':recover_job,'expected_status':'queued','expected_sequence':1}
                recovered=await mcp.call_tool('cancel_music_job_recoverable',recover)
                assert not recovered.is_error and recovered.structured_content['result_status']=='cancelled'
                assert (await mcp.call_tool('cancel_music_job_recoverable',recover)).structured_content==recovered.structured_content
                assert (await mcp.call_tool('get_music_job_cancellation',{'request_key':recover['request_key']})).structured_content==recovered.structured_content
                assert (await mcp.call_tool('cancel_music_job_recoverable',{**recover,'expected_sequence':2})).is_error
                retry_parent_args={'request':{**args['request'],'request_key':str(uuid4())}}
                retry_parent=(await mcp.call_tool('enqueue_music_job',retry_parent_args)).structured_content['job_id']
                owned=queue.claim(); assert owned.job.id == retry_parent
                queue.fail(retry_parent, owned.token, 'worker_error')
                failed=(await mcp.call_tool('get_job_control_context',{'job_id':retry_parent})).structured_content
                retry={'job_id':retry_parent,'request_key':str(uuid4()),'expected_status':'failed','expected_sequence':failed['sequence']}
                attempt=await mcp.call_tool('retry_music_job',retry)
                assert not attempt.is_error and attempt.structured_content['created']
                again=await mcp.call_tool('retry_music_job',retry)
                assert not again.is_error and not again.structured_content['created']
                assert attempt.structured_content['job_id']==again.structured_content['job_id']
                assert (await mcp.call_tool('retry_music_job',{**retry,'expected_sequence':1})).is_error
                lost={**args['request'],'request_key':str(uuid4())}
                body=json.dumps(lost).encode()
                with socket.create_connection(('127.0.0.1',port),timeout=2) as connection:
                    header=(f'POST /api/v1/jobs HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {JOBS_WRITE_TOKEN}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode()
                    connection.sendall(header+body)
                for _ in range(100):
                    recovered=await mcp.call_tool('get_music_job_by_request',{'request_key':lost['request_key']})
                    if not recovered.is_error:break
                    await asyncio.sleep(.05)
                assert not recovered.is_error and recovered.structured_content['job']['status']=='queued'
                repeated=await mcp.call_tool('enqueue_music_job',{'request':lost})
                assert not repeated.is_error and not repeated.structured_content['created'] and repeated.structured_content['job_id']==recovered.structured_content['job']['id']
                invalid=await mcp.call_tool('enqueue_music_job',{'request':{**args['request'],'seed':True,'style':'soukromý-test'}})
                assert invalid.is_error and 'soukromý-test' not in str(invalid.content)
        asyncio.run(exercise())
    finally:
        process.terminate(); stdout,stderr=process.communicate(timeout=10); engine.dispose()
    assert all(token not in stdout+stderr for token in (JOBS_TOKEN,JOBS_WRITE_TOKEN,JOBS_CANCEL_TOKEN,JOBS_INPUT_TOKEN))


def test_real_stdio_mcp_client_reassembles_approved_audio(tmp_path, monkeypatch, capfd):
    from test_playlist import make_track
    from test_visual_media import upload
    from sqlalchemy.orm import Session
    from newsrs.models import Article
    from newsrs.article_revisions import ensure_current_revision
    _, engine, queue, spec, ordinary, feed, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    assert ordinary.put('/api/v1/agent-scene-library/settings',json={'mode':'direct','expected_revision':0}).status_code == 200
    with Session(engine) as session:
        candidate = Article(feed_id=feed['id'], identity_key='b' * 64, title='Výběr agenta')
        session.add(candidate); session.flush(); ensure_current_revision(session, candidate)
        candidate_id = candidate.id; session.commit()
    from newsrs.feed_conflicts import record_conflict, time_text
    from newsrs.rss_parse import parse_feed
    from newsrs.models import utc_now
    entry = parse_feed(b'<rss><channel><item><guid>conflict</guid><title>Nejasna zprava</title></item></channel></rss>', feed['url'])[0]
    with Session(engine) as session:
        record_conflict(session, feed['id'], entry, [session.get(Article, candidate_id)], time_text(utc_now()))
        session.commit()
    assert ordinary.put(f"/api/v1/feeds/{feed['id']}/selection-rule", json={'enabled':True,'terms':['test'], 'max_age_hours':24, 'expected_revision':0}).status_code == 200
    job, _ = queue.enqueue('mcp-audio', JobSpec(spec.lyric_revision_id, 'yue2', 'test-model', 10, 42))
    lease = queue.claim()
    folder = tmp_path / 'music-artifacts'; folder.mkdir(mode=0o700)
    audio = folder / f'{job.id}.wav'
    with wave.open(str(audio), 'wb') as output:
        output.setnchannels(2); output.setsampwidth(2); output.setframerate(48000); output.writeframes(b'\0\0\0\0' * 96000)
    original = audio.read_bytes(); digest = hashlib.sha256(original).hexdigest()
    queue.finish_artifact(job.id, lease.token, digest, {'bytes': len(original), 'frames': 96000, 'sample_rate': 48000, 'channels': 2, 'sample_width': 2})
    assert ordinary.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    second_track = make_track(tmp_path, queue, spec, 'mcp-audio-second')
    assert ordinary.post(f'/api/v1/tracks/{second_track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    review_track = make_track(tmp_path, queue, spec, 'mcp-review-request')
    draft_track = make_track(tmp_path, queue, spec, 'mcp-draft-review')
    entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': job.id, 'expected_revision': 0}).json()['entries'][0]['id']
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
    asset = upload(ordinary).json()
    scene = ordinary.post('/api/v1/visual/scenes', json={'name': 'MCP scéna', 'items': [{'asset_id': asset['id']}],
        'overlays': [{'asset_id': asset['id']}], 'text_layers': [{'content': 'Zkušební titulek'}]}).json()
    prompt = ordinary.post('/api/v1/prompts', json={'name':'MCP šablona','instruction':'Původní'}).json()
    ordinary.post(f"/api/v1/prompts/{prompt['id']}/revisions", json={'expected_revision_id':prompt['current']['id'],'instruction':'Upravené'})
    env = os.environ.copy(); env.update(NEWSRS_AGENT_PLAYLIST_TOKEN=PLAYLIST_TOKEN, NEWSRS_AGENT_AUDIO_TOKEN=AUDIO_TOKEN,
        NEWSRS_AGENT_SCENES_TOKEN=SCENES_TOKEN, NEWSRS_AGENT_SCENES_WRITE_TOKEN=SCENES_WRITE_TOKEN, NEWSRS_AGENT_PROMPTS_TOKEN=PROMPTS_TOKEN,
        NEWSRS_AGENT_NEWS_TOKEN=NEWS_TOKEN, NEWSRS_AGENT_LYRICS_TOKEN=LYRICS_TOKEN, NEWSRS_AGENT_JOBS_TOKEN=JOBS_TOKEN,
        NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN=WRITE_TOKEN, NEWSRS_AGENT_NEWS_WRITE_TOKEN=NEWS_WRITE_TOKEN, NEWSRS_AGENT_LYRICS_WRITE_TOKEN=LYRICS_WRITE_TOKEN, NEWSRS_AGENT_STREAM_SETTINGS_TOKEN=STREAM_TOKEN,
        NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN=STREAM_WRITE_TOKEN, NEWSRS_AGENT_TRACKS_TOKEN=TRACKS_TOKEN,
        NEWSRS_AGENT_PROMPTS_PREVIEW_TOKEN=PROMPTS_PREVIEW_TOKEN, NEWSRS_AGENT_TRACK_AUDIO_TOKEN=TRACK_AUDIO_TOKEN, NEWSRS_AGENT_TRACKS_WRITE_TOKEN=TRACKS_WRITE_TOKEN, NEWSRS_AGENT_TRACKS_REVIEW_TOKEN=TRACKS_REVIEW_TOKEN, NEWSRS_AGENT_PLAYBACK_READ_TOKEN=PLAYBACK_READ_TOKEN, NEWSRS_AGENT_PLAYLIST_RULES_WRITE_TOKEN=PLAYLIST_RULES_WRITE_TOKEN)
    backend_dir = Path(__file__).resolve().parents[1]
    process = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--port', str(port)], cwd=backend_dir,
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/playlist', headers={'Authorization': 'Bearer ' + PLAYLIST_TOKEN}), timeout=1): pass
                break
            except URLError: time.sleep(0.05)
        else: raise AssertionError('Test service did not start')

        async def exercise():
            options = {'NEWSRS_AGENT_PLAYLIST_TOKEN': PLAYLIST_TOKEN, 'NEWSRS_AGENT_AUDIO_TOKEN': AUDIO_TOKEN,
                       'NEWSRS_AGENT_SCENES_TOKEN': SCENES_TOKEN, 'NEWSRS_AGENT_SCENES_WRITE_TOKEN': SCENES_WRITE_TOKEN, 'NEWSRS_AGENT_PROMPTS_TOKEN': PROMPTS_TOKEN, 'NEWSRS_AGENT_PROMPTS_PREVIEW_TOKEN': PROMPTS_PREVIEW_TOKEN,
                       'NEWSRS_AGENT_NEWS_TOKEN': NEWS_TOKEN, 'NEWSRS_AGENT_LYRICS_TOKEN': LYRICS_TOKEN, 'NEWSRS_AGENT_JOBS_TOKEN': JOBS_TOKEN,
                       'NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN': WRITE_TOKEN, 'NEWSRS_AGENT_NEWS_WRITE_TOKEN': NEWS_WRITE_TOKEN, 'NEWSRS_AGENT_LYRICS_WRITE_TOKEN': LYRICS_WRITE_TOKEN, 'NEWSRS_AGENT_STREAM_SETTINGS_TOKEN': STREAM_TOKEN,
                       'NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN': STREAM_WRITE_TOKEN,
                       'NEWSRS_AGENT_TRACKS_TOKEN':TRACKS_TOKEN, 'NEWSRS_AGENT_TRACK_AUDIO_TOKEN':TRACK_AUDIO_TOKEN,
                       'NEWSRS_AGENT_TRACKS_WRITE_TOKEN':TRACKS_WRITE_TOKEN, 'NEWSRS_AGENT_TRACKS_REVIEW_TOKEN':TRACKS_REVIEW_TOKEN, 'NEWSRS_AGENT_PLAYBACK_READ_TOKEN':PLAYBACK_READ_TOKEN, 'NEWSRS_AGENT_PLAYLIST_RULES_WRITE_TOKEN':PLAYLIST_RULES_WRITE_TOKEN,
                       'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}
            params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options, cwd=backend_dir)
            async with Client(params) as mcp:
                listed = await mcp.list_tools()
                assert {tool.name for tool in listed.tools} == {'get_visual_media_capabilities', 'check_obs_direct', 'get_work_link_cleanup_policy', 'get_work_link_cleanup', 'request_work_link_cleanup', 'list_completed_music_work_links', 'create_orphan_music_snapshot', 'get_orphan_music_snapshot', 'read_orphan_music_chunk', 'release_orphan_music_snapshot', 'count_completed_music_work_links', 'list_unregistered_music_results', 'list_unregistered_music_partials', 'get_backup_upload_evidence', 'list_backup_uploads', 'get_backup_upload', 'begin_backup_upload', 'put_backup_upload_part', 'complete_backup_upload', 'cancel_backup_upload', 'get_backup_cleanup_policy', 'get_backup_cleanup', 'request_backup_cleanup', 'list_backup_verification_leftovers', 'get_agent_platform_support', 'edit_prompt_recoverable', 'get_prompt_edit_receipt', 'get_music_style_edit_receipt', 'edit_music_style_recoverable', 'get_creation_set_edit_receipt', 'edit_creation_set_recoverable', 'get_vst3_host_status', 'list_vst3_snapshots', 'get_vst3_live_check_policy', 'get_vst3_live_check_request', 'request_vst3_live_check', 'execute_vst3_live_check', 'get_vst3_snapshot_delete_context', 'get_vst3_snapshot_delete_policy', 'get_vst3_snapshot_delete_request', 'request_vst3_snapshot_delete', 'execute_vst3_snapshot_delete', 'get_engine_import_context', 'get_engine_import_policy', 'get_engine_import_request', 'request_engine_import', 'execute_engine_import', 'get_model_partial_context', 'get_model_partial_discard_policy', 'get_model_partial_discard_request', 'request_model_partial_discard', 'execute_model_partial_discard', 'get_manual_transfer_context', 'get_manual_transfer_cancel_policy', 'get_manual_transfer_cancel_request', 'request_manual_transfer_cancel', 'execute_manual_transfer_cancel', 'get_provider_change_capabilities', 'get_provider_change_policy', 'get_provider_change_request', 'request_provider_credential_save', 'execute_provider_credential_save', 'request_provider_credential_delete', 'execute_provider_credential_delete', 'get_provider_credential_context', 'get_session_policy', 'get_session_request', 'request_session_observation', 'request_session_revocation', 'list_vst3_preview_cleanup', 'get_vst3_preview_policy', 'get_vst3_preview', 'request_vst3_preview', 'execute_vst3_preview', 'read_vst3_preview_chunk', 'cleanup_vst3_preview', 'list_vst3_pending_publications', 'get_vst3_recovery_context', 'get_vst3_recovery_policy', 'get_vst3_recovery_request', 'request_vst3_recover', 'execute_vst3_recover', 'request_vst3_discard', 'execute_vst3_discard', 'get_vst3_render_policy', 'get_vst3_render', 'request_vst3_render', 'execute_vst3_render', 'get_vst3_scan_policy', 'get_vst3_scan', 'inspect_vst3_snapshot', 'request_vst3_scan', 'execute_vst3_scan', 'get_vst3_setting', 'get_vst3_setting_request', 'create_vst3_setting', 'delete_vst3_setting', 'get_visual_delete_policy', 'get_visual_delete', 'request_visual_delete', 'list_open_visual_imports', 'get_visual_import', 'begin_visual_import', 'write_visual_import_chunk', 'complete_visual_import', 'cancel_visual_import', 'list_vst3_settings', 'list_visual_assets', 'get_visual_asset', 'read_visual_asset_chunk', 'get_music_start_context', 'get_music_start_policy', 'get_music_start_request', 'request_music_start', 'execute_music_start', 'get_model_verification', 'verify_music_model', 'get_model_license_request', 'request_model_license_acknowledgment', 'check_provider_credential', 'get_model_transfer_context', 'get_model_transfer_request', 'request_model_download', 'execute_model_download', 'request_model_import', 'execute_model_import', 'cancel_model_transfer', 'get_model_source_policy', 'get_model_source_request', 'request_model_source', 'get_music_runtime_status', 'get_saved_acestep_settings', 'get_acestep_settings_policy', 'get_acestep_settings_request', 'request_acestep_settings', 'execute_acestep_settings', 'list_stream_profile_revisions', 'get_stream_profile_revision', 'get_hls_control_policy', 'get_hls_control_request', 'request_hls_start', 'execute_hls_start', 'request_hls_stop', 'execute_hls_stop', 'request_hls_skip', 'execute_hls_skip', 'request_hls_effect', 'execute_hls_effect', 'get_hls_bridge_control', 'get_hls_bridge_effect_control', 'get_hls_bridge_effect_status', 'get_hls_bridge_capabilities', 'get_hls_bridge_status', 'get_visual_bridge_status', 'get_managed_model_removal_context', 'get_model_removal_policy', 'get_model_removal_request', 'request_managed_model_removal', 'execute_managed_model_removal', 'get_visual_control_policy', 'get_visual_control_request', 'request_visual_bridge_start', 'execute_visual_bridge_start', 'request_visual_bridge_stop', 'execute_visual_bridge_stop', 'get_hls_bridge_manifest', 'get_hls_bridge_live', 'export_local_m3u', 'get_idle_player_context', 'get_local_start_request', 'request_local_start', 'get_local_control_context', 'get_local_control_policy', 'get_local_control_request', 'request_local_control', 'get_local_player_status', 'get_feed_conflict_policy', 'get_feed_conflict_action_context', 'get_feed_conflict_request', 'request_feed_conflict_action', 'get_opml_policy', 'preview_opml_import', 'get_opml_import', 'request_opml_import', 'export_opml_sources', 'get_feed_delete_policy', 'get_feed_delete_request', 'request_feed_delete', 'preview_prompt_import', 'get_prompt_import', 'export_prompts', 'import_prompts', 'list_prompts', 'get_prompt', 'list_prompt_revisions', 'create_prompt', 'create_prompt_recoverable', 'get_prompt_creation', 'revise_prompt', 'revise_prompt_recoverable', 'get_prompt_revision', 'preview_prompt', 'get_prompt_metadata_context', 'get_prompt_metadata_request', 'update_prompt_metadata', 'list_music_styles', 'get_music_style', 'list_music_style_revisions', 'get_music_style_revision', 'create_music_style', 'update_music_style', 'duplicate_music_style', 'get_music_style_creation', 'create_music_style_recoverable', 'duplicate_music_style_recoverable', 'get_obs_metrics', 'get_obs_status', 'get_obs_output_profile', 'list_obs_vst_sources', 'inspect_obs_vst_source', 'get_obs_vst_policy', 'get_obs_vst_request', 'request_obs_vst_toggle', 'execute_obs_vst_toggle', 'get_obs_vst_dialog_policy', 'request_obs_vst_dialog', 'execute_obs_vst_dialog', 'get_obs_scene_create_capabilities', 'get_obs_scene_create_policy', 'get_obs_scene_create_request', 'request_obs_scene_create', 'execute_obs_scene_create', 'list_creation_sets', 'get_creation_set', 'get_creation_set_revision', 'preview_creation_set_import', 'get_creation_set_import', 'get_creation_set_import_origin', 'import_creation_set', 'export_creation_set_revision', 'list_creation_set_revisions', 'create_creation_set', 'update_creation_set', 'duplicate_creation_set', 'get_creation_set_creation', 'create_creation_set_recoverable', 'duplicate_creation_set_recoverable', 'prepare_creation_set', 'list_text_generations', 'get_text_generation', 'get_text_generation_by_request', 'get_text_generation_input', 'start_local_text_generation', 'start_cloud_text_generation', 'list_text_generation_plugins', 'start_plugin_text_generation', 'playlist_list', 'playlist_preview', 'playlist_get_rules', 'playlist_get_entry_policy', 'playlist_get_entry_request', 'playlist_request_entry_change', 'playlist_get_rule_policy', 'playlist_get_rule_request', 'playlist_request_rules', 'playlist_playback_status', 'playlist_add', 'playlist_remove', 'playlist_reorder', 'audio_read_chunk', 'list_feeds', 'get_feed_creation', 'create_feed', 'get_feed_configuration', 'get_feed_update_policy', 'get_feed_update_request', 'request_feed_update', 'get_feed_refresh_policy', 'get_feed_refresh_request', 'request_feed_refresh', 'execute_feed_refresh', 'get_feed_rule_policy', 'get_feed_rule_request', 'request_feed_selection_rule', 'get_feed_selection_rule', 'list_feed_conflicts', 'get_feed_conflict_candidate', 'list_articles', 'list_article_revisions', 'get_article_revision', 'list_article_decisions', 'get_article_decision_context', 'decide_article', 'get_article_review_policy', 'get_article_review', 'get_article_reviews', 'request_article_review', 'request_article_reviews', 'list_lyrics', 'get_lyric', 'get_lyric_generation_input', 'get_lyric_review_policy', 'get_lyric_review', 'request_lyric_approval', 'list_lyric_revisions', 'create_lyric_draft', 'edit_lyric_draft', 'edit_lyric_draft_recoverable', 'get_lyric_edit_receipt', 'get_lyric_creation_receipt', 'list_jobs', 'get_job', 'get_music_job_by_request', 'get_music_job_input', 'enqueue_music_job', 'get_job_control_context', 'get_music_job_event', 'get_music_job_cancellation', 'retry_music_job', 'cancel_music_job', 'cancel_music_job_recoverable', 'list_tracks', 'get_track_decision_context', 'decide_track', 'get_track_review_policy', 'get_track_review', 'request_track_review', 'track_audio_read_chunk', 'list_scenes', 'get_scene', 'list_scene_revisions', 'get_scene_revision', 'create_scene', 'update_scene', 'get_scene_library_policy', 'get_scene_library_request', 'request_scene_library_change', 'list_stream_capabilities', 'list_stream_profiles', 'get_stream_profile', 'validate_stream_profile', 'create_stream_profile', 'create_stream_profile_recoverable', 'update_stream_profile', 'update_stream_profile_recoverable', 'get_stream_profile_edit_receipt', 'preview_stream_profile_apply', 'apply_stream_profile', 'get_obs_video_review_policy', 'get_obs_video_review', 'request_obs_video_apply', 'execute_obs_video_request', 'get_obs_stream_policy', 'get_obs_stream_request', 'preview_obs_stream', 'request_obs_stream_start', 'request_obs_stream_stop', 'execute_obs_stream_start', 'execute_obs_stream_stop', 'get_obs_scene_policy', 'get_obs_scene_request', 'preview_obs_scene', 'request_obs_scene_switch', 'execute_obs_scene_switch', 'request_obs_scene_audio', 'execute_obs_scene_audio', 'request_obs_scene_visual', 'execute_obs_scene_visual', 'get_obs_sync_policy', 'get_obs_sync_request', 'preview_obs_playlist_sync', 'request_obs_playlist_sync', 'execute_obs_playlist_sync', 'get_music_queue_active', 'get_music_queue_next', 'get_workflow_summary', 'get_article_related_lyrics', 'get_agent_capabilities', 'check_agent_permission', 'list_activity', 'list_access_history', 'get_system_metrics', 'list_backup_catalog', 'list_restored_datasets', 'read_backup_chunk', 'get_backup_creation', 'create_backup', 'get_backup_verify_context', 'get_backup_verification', 'verify_backup', 'get_backup_restore', 'restore_backup', 'get_dataset_selection_context', 'get_dataset_selection_request', 'request_dataset_selection', 'execute_dataset_selection', 'get_plugin_registry_context', 'inspect_local_text_plugin', 'get_plugin_registry_request', 'request_plugin_registry_change', 'execute_plugin_registry_change', 'get_alerts', 'get_agent_review_summary', 'list_alert_history', 'list_obs_alert_history', 'list_live_alert_history', 'get_alert_thresholds', 'get_alert_settings_request', 'update_alert_thresholds', 'update_obs_alert_monitor'}
                rules = await mcp.call_tool('playlist_get_rules', {})
                assert not rules.is_error and rules.structured_content == {'repeat':False, 'skip_invalid':False, 'auto_add_approved':False, 'revision':0}
                assert ordinary.put('/api/v1/playlist/rules', json={'repeat':True,'skip_invalid':True,'auto_add_approved':False,'expected_revision':0}).status_code == 200
                rules = await mcp.call_tool('playlist_get_rules', {})
                assert rules.structured_content == {'repeat':True, 'skip_invalid':True, 'auto_add_approved':False, 'revision':1}
                assert (await mcp.call_tool('playlist_get_rule_policy', {})).structured_content == {'revision':0, 'mode':'review'}
                rule_id = str(uuid4())
                rule_request = {'request_id':rule_id, 'expected_revision':1, 'repeat':False, 'skip_invalid':False, 'auto_add_approved':False}
                pending = await mcp.call_tool('playlist_request_rules', {'request':rule_request})
                assert not pending.is_error and pending.structured_content['status'] == 'pending'
                assert (await mcp.call_tool('playlist_request_rules', {'request':rule_request})).structured_content == pending.structured_content
                assert ordinary.post('/api/v1/agent-playlist-rules/requests/'+rule_id+'/accept').status_code == 200
                recovered = await mcp.call_tool('playlist_get_rule_request', {'request_id':rule_id})
                assert not recovered.is_error and recovered.structured_content['status'] == 'accepted' and recovered.structured_content['result_revision'] == 2
                assert (await mcp.call_tool('playlist_playback_status', {})).structured_content == {'reported':None}
                lease = ordinary.post('/api/v1/playback/lease/acquire').json()['token']
                assert ordinary.post('/api/v1/playback/lease/heartbeat', json={'token':lease,'entry_id':entry}).status_code == 200
                report = await mcp.call_tool('playlist_playback_status', {})
                assert not report.is_error and report.structured_content['reported']['entry_id'] == entry
                assert ordinary.post('/api/v1/playback/lease/release', json={'token':lease}).json()['released']
                assert (await mcp.call_tool('playlist_playback_status', {})).structured_content == {'reported':None}
                prompts = await mcp.call_tool('list_prompts', {'query':'MCP', 'limit':1})
                assert not prompts.is_error and prompts.structured_content['items'][0]['id'] == prompt['id']
                preview = await mcp.call_tool('preview_prompt', {'prompt_id':prompt['id'], 'request':{'article_id':article['id'], 'style':'syntetický styl'}})
                assert not preview.is_error and preview.structured_content['article_revision_id'] == article['current_revision_id']
                assert 'syntetický styl' in preview.structured_content['source_message']
                only_paused = await mcp.call_tool('list_prompts', {'query':'MCP', 'enabled':False})
                assert not only_paused.is_error and only_paused.structured_content['items'] == []
                detail = await mcp.call_tool('get_prompt', {'prompt_id':prompt['id']})
                assert not detail.is_error and detail.structured_content['current']['instruction'] == 'Upravené'
                old = await mcp.call_tool('list_prompt_revisions', {'prompt_id':prompt['id'], 'limit':1, 'offset':1})
                assert not old.is_error and old.structured_content['items'][0]['instruction'] == 'Původní'
                assert old.structured_content['items'][0]['prompt_id'] == prompt['id']
                annotations = {tool.name: tool.annotations for tool in listed.tools}
                assert annotations['list_scenes'].read_only_hint and annotations['get_scene'].read_only_hint
                assert annotations['update_scene'].destructive_hint
                scene_tool = next(tool for tool in listed.tools if tool.name == 'update_scene')
                assert {'name', 'items', 'overlays', 'text_layers', 'transition', 'confirmed', 'expected_revision'} <= set(scene_tool.input_schema['$defs']['AgentSceneUpdate']['required'])
                write_id = str(uuid4())
                scene_data = {'name': 'Agentní scéna', 'items': [], 'overlays': [], 'text_layers': [{'content': 'Test'}], 'transition': 'fade', 'confirmed': True}
                new_scene = await mcp.call_tool('create_scene', {'scene_id': write_id, 'scene': scene_data})
                assert not new_scene.is_error and new_scene.structured_content['id'] == write_id
                change = {**scene_data, 'name': 'Změněná scéna', 'text_layers': [{'content': 'Nový text'}], 'expected_revision': 1}
                changed = await mcp.call_tool('update_scene', {'scene_id': write_id, 'scene': change})
                assert not changed.is_error and changed.structured_content['revision'] == 2
                history = await mcp.call_tool('list_scene_revisions', {'scene_id': write_id, 'limit': 1})
                assert not history.is_error and history.structured_content['items'][0]['origin'] == 'agent'
                assert history.structured_content['items'][0]['sequence'] == 2 and history.structured_content['next_offset'] == 1
                older = await mcp.call_tool('list_scene_revisions', {'scene_id': write_id, 'limit': 1, 'offset': 1})
                assert older.structured_content['items'][0]['sequence'] == 1
                old_scene = await mcp.call_tool('get_scene_revision', {'scene_id': write_id, 'revision': 1})
                assert not old_scene.is_error and old_scene.structured_content['name'] == 'Agentní scéna'
                assert old_scene.structured_content['origin'] == 'agent' and old_scene.structured_content['text_layers'][0]['content'] == 'Test'
                assert (await mcp.call_tool('get_scene_revision', {'scene_id': write_id, 'revision': 9})).is_error
                assert (await mcp.call_tool('list_scene_revisions', {'scene_id': '../bad'})).is_error
                assert (await mcp.call_tool('update_scene', {'scene_id': write_id, 'scene': change})).is_error
                assert (await mcp.call_tool('create_scene', {'scene_id': str(uuid4()), 'scene': {'name': 'Neúplné', 'confirmed': True}})).is_error
                scenes = await mcp.call_tool('list_scenes', {'query': 'MCP', 'limit': 1})
                assert not scenes.is_error and scenes.structured_content['items'][0]['id'] == scene['id']
                detail = await mcp.call_tool('get_scene', {'scene_id': scene['id']})
                assert not detail.is_error and detail.structured_content['text_layers'][0]['content'] == 'Zkušební titulek'
                assert detail.structured_content['items'][0]['asset_id'] == asset['id']
                assert detail.structured_content['overlays'][0]['asset_id'] == asset['id']
                assert (await mcp.call_tool('get_scene', {'scene_id': '../bad'})).is_error
                edit_tool = next(tool for tool in listed.tools if tool.name == 'update_stream_profile')
                required = edit_tool.input_schema['$defs']['AgentUpdateDraft']['required']
                assert {'name', 'platform', 'video_kbps', 'measured_at', 'expected_revision'} <= set(required)
                assert annotations['playlist_list'].read_only_hint is True
                assert annotations['playlist_remove'].destructive_hint is True
                assert annotations['playlist_add'].read_only_hint is False
                assert annotations['get_article_decision_context'].read_only_hint is True
                assert annotations['decide_article'].read_only_hint is False
                assert annotations['list_lyric_revisions'].read_only_hint is True
                assert annotations['edit_lyric_draft'].destructive_hint is True
                assert annotations['edit_lyric_draft_recoverable'].destructive_hint is True
                context = await mcp.call_tool('get_article_decision_context', {'article_id': candidate_id})
                assert not context.is_error and context.structured_content['sequence'] == 0
                decision_args = {'article_id': candidate_id, 'decision': 'selected',
                                 'expected_revision_id': context.structured_content['revision_id'], 'expected_sequence': 0}
                result = await mcp.call_tool('decide_article', decision_args)
                assert not result.is_error and result.structured_content['context']['origin'] == 'agent'
                assert (await mcp.call_tool('decide_article', decision_args)).is_error
                feeds = await mcp.call_tool('list_feeds', {'limit': 1})
                assert not feeds.is_error and feeds.structured_content['items'][0]['id'] == feed['id']
                assert feeds.structured_content['next_offset'] == 1
                last_feed_page = await mcp.call_tool('list_feeds', {'limit': 1, 'offset': 1})
                assert not last_feed_page.is_error and last_feed_page.structured_content == {'items': [], 'next_offset': None}
                rule = await mcp.call_tool('get_feed_selection_rule', {'feed_id': feed['id']})
                assert not rule.is_error and rule.structured_content['revision'] == 1 and rule.structured_content['enabled'] is True and rule.structured_content['terms'] == ['test']
                conflicts = await mcp.call_tool('list_feed_conflicts', {'feed_id': feed['id']})
                assert not conflicts.is_error and conflicts.structured_content['next_offset'] is None
                assert conflicts.structured_content['items'][0]['snapshot']['item']['title'] == 'Nejasna zprava'
                assert conflicts.structured_content['items'][0]['snapshot']['candidates'][0]['id'] == candidate_id
                comparison = await mcp.call_tool('get_feed_conflict_candidate', {'feed_id':feed['id'], 'conflict_id':conflicts.structured_content['items'][0]['id'], 'article_id':candidate_id})
                assert not comparison.is_error and comparison.structured_content['captured']['id'] == comparison.structured_content['current']['id']
                assert (await mcp.call_tool('get_feed_selection_rule', {'feed_id':'../bad'})).is_error
                assert (await mcp.call_tool('list_feed_conflicts', {'feed_id':feed['id'], 'state':'invalid'})).is_error
                articles = await mcp.call_tool('list_articles', {'decision': 'selected', 'query': 'Zprava'})
                assert not articles.is_error and articles.structured_content['items'][0]['id'] == article['id']
                filtered_articles = await mcp.call_tool('list_articles', {'decision':'selected', 'feed_id':feed['id'], 'current_only':True, 'query':'Zprava'})
                assert not filtered_articles.is_error and [item['id'] for item in filtered_articles.structured_content['items']] == [article['id']]
                other_feed = await mcp.call_tool('list_articles', {'feed_id':'00000000-0000-4000-8000-000000000001', 'current_only':True})
                assert not other_feed.is_error and other_feed.structured_content['items'] == []
                assert (await mcp.call_tool('list_articles', {'feed_id':'invalid'})).is_error
                assert (await mcp.call_tool('list_articles', {'current_only':'yes'})).is_error
                lyrics = await mcp.call_tool('list_lyrics', {})
                assert not lyrics.is_error and lyrics.structured_content['items'][0]['id'] == lyric['id']
                assert 'body' not in lyrics.structured_content['items'][0]
                filtered = await mcp.call_tool('list_lyrics', {'status':'approved', 'query':lyric['current']['title'].upper(), 'sources_current':True, 'source_article_id':article['id']})
                assert not filtered.is_error and [item['id'] for item in filtered.structured_content['items']] == [lyric['id']]
                assert 'body' not in filtered.structured_content['items'][0]
                assert (await mcp.call_tool('list_lyrics', {'sources_current':'yes'})).is_error
                assert (await mcp.call_tool('list_lyrics', {'source_article_id':'invalid'})).is_error
                detail = await mcp.call_tool('get_lyric', {'document_id': lyric['id']})
                assert not detail.is_error and detail.structured_content['current']['body'] == 'Sloka'
                draft_args = {'article_id':candidate_id, 'article_revision_id':context.structured_content['revision_id'],
                              'title':'Agentní text', 'body':'Testovací sloka', 'request_key':str(uuid4()),
                              'additional_sources':[{'article_id':article['id'], 'article_revision_id':article['current_revision_id']}]}
                draft = await mcp.call_tool('create_lyric_draft', draft_args)
                assert not draft.is_error and draft.structured_content['created']
                created_id = draft.structured_content['document_id']; original_revision = draft.structured_content['original_revision_id']
                draft_page = await mcp.call_tool('list_lyrics', {'status':'draft', 'query':'Agentní text', 'sources_current':True, 'source_article_id':candidate_id})
                assert not draft_page.is_error and [item['id'] for item in draft_page.structured_content['items']] == [created_id]
                assert (await mcp.call_tool('list_lyrics', {'status':'approved', 'query':'Agentní text'})).structured_content['items'] == []
                created_lyric = (await mcp.call_tool('get_lyric', {'document_id':created_id})).structured_content
                assert created_lyric['origin'] == 'agent' and created_lyric['current']['editor'] == 'agent'
                assert [(s['article_id'],s['article_revision_id']) for s in created_lyric['sources']] == [(candidate_id,context.structured_content['revision_id']),(article['id'],article['current_revision_id'])]
                invalid_draft = await mcp.call_tool('create_lyric_draft', {**draft_args, 'title':'X' * 201, 'body':'soukromá-zkušební-sloka'})
                assert invalid_draft.is_error and 'soukromá-zkušební-sloka' not in str(invalid_draft.content)
                replay = await mcp.call_tool('create_lyric_draft', draft_args)
                assert not replay.is_error and not replay.structured_content['created'] and replay.structured_content['document_id'] == created_id
                assert (await mcp.call_tool('create_lyric_draft', {**draft_args,'body':'Jiné znění'})).is_error
                change_args = {'document_id':created_id,'expected_revision_id':original_revision,'title':'Agentní text','body':'Upravená sloka'}
                changed = await mcp.call_tool('edit_lyric_draft', change_args)
                assert not changed.is_error and changed.structured_content['changed']
                assert (await mcp.call_tool('get_lyric', {'document_id':created_id})).structured_content['current']['editor'] == 'agent'
                assert (await mcp.call_tool('edit_lyric_draft', change_args)).is_error
                history = await mcp.call_tool('list_lyric_revisions', {'document_id':created_id,'limit':1})
                assert not history.is_error and history.structured_content['items'][0]['body'] == 'Upravená sloka' and history.structured_content['next_offset'] == 1
                direct_id = str(uuid4())
                direct_request = {'article_id':candidate_id,'request':{'request_id':direct_id,'decision':'selected','expected_revision_id':context.structured_content['revision_id'],'expected_sequence':1}}
                direct = await mcp.call_tool('request_article_review',direct_request)
                assert not direct.is_error and direct.structured_content['status'] == 'accepted' and direct.structured_content['changed'] is False
                assert (await mcp.call_tool('request_article_review',direct_request)).structured_content == direct.structured_content
                assert (await mcp.call_tool('get_article_review',{'request_id':direct_id})).structured_content == direct.structured_content
                assert ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'review','expected_revision':1}).status_code == 200
                assert (await mcp.call_tool('get_article_review_policy',{})).structured_content == {'revision':2,'mode':'review'}
                pending_id = str(uuid4())
                article_request = {'article_id':candidate_id,'request':{'request_id':pending_id,'decision':'rejected','expected_revision_id':context.structured_content['revision_id'],'expected_sequence':1}}
                assert (await mcp.call_tool('decide_article',{'article_id':candidate_id,**{k:v for k,v in article_request['request'].items() if k!='request_id'}})).is_error
                pending = await mcp.call_tool('request_article_review',article_request)
                assert not pending.is_error and pending.structured_content['status'] == 'pending'
                assert (await mcp.call_tool('request_article_review',article_request)).structured_content == pending.structured_content
                assert ordinary.post('/api/v1/agent-article-reviews/requests/'+pending_id+'/accept').status_code == 200
                recovered = await mcp.call_tool('get_article_review',{'request_id':pending_id})
                assert not recovered.is_error and recovered.structured_content['status'] == 'accepted' and recovered.structured_content['result_sequence'] == 2
                batch_items = []
                for aid in (candidate_id, article['id']):
                    ctx = (await mcp.call_tool('get_article_decision_context', {'article_id':aid})).structured_content
                    batch_items.append({'article_id':aid,'request_id':str(uuid4()),'decision':'deferred',
                                        'expected_revision_id':ctx['revision_id'],'expected_sequence':ctx['sequence']})
                batch = await mcp.call_tool('request_article_reviews', {'request':{'items':batch_items}})
                assert not batch.is_error, batch
                for item in batch_items:
                    receipt = await mcp.call_tool('get_article_review', {'request_id':item['request_id']})
                    assert not receipt.is_error and receipt.structured_content['status']=='pending'
                assert not (await mcp.call_tool('request_article_reviews', {'request':{'items':batch_items}})).is_error
                jobs = await mcp.call_tool('list_jobs', {})
                assert not jobs.is_error and job.id in [item['id'] for item in jobs.structured_content['items']]
                assert (await mcp.call_tool('get_job', {'job_id': job.id})).structured_content['id'] == job.id
                track_page = await mcp.call_tool('list_tracks', {'status':'draft', 'limit':1})
                assert not track_page.is_error and track_page.structured_content['items'][0]['id'] == draft_track
                assert track_page.structured_content['next_offset'] == 1
                assert (await mcp.call_tool('list_tracks', {'lyric_document_id':'invalid'})).is_error
                assert (await mcp.call_tool('list_tracks', {'limit':26})).is_error
                track_context = await mcp.call_tool('get_track_decision_context', {'artifact_id':draft_track})
                assert not track_context.is_error and track_context.structured_content['status']=='draft'
                assert track_context.structured_content['vst3_clipped_samples'] == []
                if sys.platform != 'win32':
                    folder = tmp_path / 'music-artifacts'
                    folder.chmod(0o755)
                    try:
                        unsafe_context = await mcp.call_tool('get_track_decision_context', {'artifact_id':draft_track})
                        assert not unsafe_context.is_error and unsafe_context.structured_content['file_present'] is False
                    finally:
                        folder.chmod(0o700)
                    assert (await mcp.call_tool('get_track_decision_context', {'artifact_id':draft_track})).structured_content['file_present'] is True

                reviewed = await mcp.call_tool('track_audio_read_chunk', {'artifact_id':draft_track})
                assert not reviewed.is_error and reviewed.structured_content['sha256']==track_context.structured_content['sha256']
                assert base64.b64decode(reviewed.structured_content['base64']) == (tmp_path/'music-artifacts'/f'{draft_track}.wav').read_bytes()
                decision={'artifact_id':draft_track,'decision':'approved','expected_sequence':0,'expected_sha256':reviewed.structured_content['sha256']}
                approved = await mcp.call_tool('decide_track', decision)
                assert not approved.is_error and approved.structured_content['decision']=='approved' and approved.structured_content['playlist_result']=='disabled'
                assert (await mcp.call_tool('decide_track',decision)).is_error
                invalid = await mcp.call_tool('decide_track', {**decision, 'expected_sha256':'soukromy-testovaci-udaj'})
                assert invalid.is_error and 'soukromy-testovaci-udaj' not in str(invalid.content)
                assert ordinary.get(f'/api/v1/tracks/{draft_track}/decisions').json()[0]['origin']=='agent'
                assert (await mcp.call_tool('get_lyric', {'document_id': '../other'})).is_error
                assert (await mcp.call_tool('list_articles', {'limit': 26})).is_error
                assert (await mcp.call_tool('list_stream_capabilities', {})).structured_content['obs'] == 'not_connected'
                created = await mcp.call_tool('create_stream_profile', {'draft': {'name': 'MCP Test', 'platform': 'youtube'}})
                assert not created.is_error
                rejected_secret = await mcp.call_tool('create_stream_profile', {'draft': {'name': 'Test', 'platform': 'youtube', 'stream_key': 'test-private-key'}})
                assert rejected_secret.is_error and 'test-private-key' not in str(rejected_secret.content)
                profile = created.structured_content; assert profile['revision'] == 1
                listed_profiles = await mcp.call_tool('list_stream_profiles', {'limit': 1})
                assert listed_profiles.structured_content['items'][0]['id'] == profile['id']
                validation = await mcp.call_tool('validate_stream_profile', {'profile_id': profile['id']})
                assert not validation.is_error and validation.structured_content['revision'] == 1
                assert validation.structured_content['validation']['applied'] is False
                update = {**profile['draft'], 'video_kbps': 7000, 'expected_revision': 1}
                incomplete = {'name': 'MCP Test', 'platform': 'youtube', 'expected_revision': 1}
                assert (await mcp.call_tool('update_stream_profile', {'profile_id': profile['id'], 'draft': incomplete})).is_error
                assert (await mcp.call_tool('update_stream_profile', {'profile_id': profile['id'], 'draft': update})).structured_content['revision'] == 2
                assert (await mcp.call_tool('update_stream_profile', {'profile_id': profile['id'], 'draft': update})).is_error
                assert (await mcp.call_tool('get_stream_profile', {'profile_id': profile['id']})).structured_content['draft']['video_kbps'] == 7000
                assert (await mcp.call_tool('get_stream_profile', {'profile_id': '../bad'})).is_error
                playlist = await mcp.call_tool('playlist_list', {})
                assert not playlist.is_error and playlist.structured_content['entries'][0]['id'] == entry
                offset = 0; assembled = bytearray(); observed_digest = None; chunks = 0
                while offset is not None:
                    arguments = {'entry_id': entry, 'offset': offset}
                    if observed_digest: arguments['expected_sha256'] = observed_digest
                    result = await mcp.call_tool('audio_read_chunk', arguments)
                    assert not result.is_error
                    value = result.structured_content
                    assert value['sha256'] == digest and value['offset'] == offset and value['total_bytes'] == len(original)
                    assembled.extend(base64.b64decode(value['base64'], validate=True))
                    observed_digest = value['sha256']; offset = value['next_offset']; chunks += 1
                assert chunks == 2 and bytes(assembled) == original
                invalid = await mcp.call_tool('audio_read_chunk', {'entry_id': entry, 'offset': 1})
                assert invalid.is_error and AUDIO_TOKEN not in str(invalid.content)
                mismatch = await mcp.call_tool('audio_read_chunk', {'entry_id': entry, 'offset': 1, 'expected_sha256': 'f' * 64})
                assert mismatch.is_error
                too_large = await mcp.call_tool('audio_read_chunk', {'entry_id': entry, 'length': 262145})
                assert too_large.is_error
                removed = await mcp.call_tool('playlist_remove', {'entry_id': entry, 'expected_revision': 1})
                assert not removed.is_error and removed.structured_content == {'revision': 2, 'changed': True}
                stale = await mcp.call_tool('playlist_add', {'artifact_id': job.id, 'expected_revision': 1})
                assert stale.is_error and WRITE_TOKEN not in str(stale.content)
                added = await mcp.call_tool('playlist_add', {'artifact_id': job.id, 'expected_revision': 2})
                assert not added.is_error and added.structured_content == {'revision': 3, 'changed': True}
                assert ordinary.put('/api/v1/agent-reviews/settings', json={'expected_revision':0,'track_decisions':'review'}).status_code == 200
                policy = await mcp.call_tool('get_track_review_policy', {})
                assert not policy.is_error and policy.structured_content['track_decisions'] == 'review'
                review_context = (await mcp.call_tool('get_track_decision_context', {'artifact_id':review_track})).structured_content
                decision_args = {'artifact_id':review_track, 'decision':'approved', 'expected_sequence':0, 'expected_sha256':review_context['sha256']}
                assert (await mcp.call_tool('decide_track', decision_args)).is_error
                review_id = str(uuid4())
                proposal = {'artifact_id':review_track, 'request':{'request_id':review_id, **{k:v for k,v in decision_args.items() if k != 'artifact_id'}}}
                pending = await mcp.call_tool('request_track_review', proposal)
                assert not pending.is_error and pending.structured_content['status'] == 'pending'
                assert (await mcp.call_tool('request_track_review', proposal)).structured_content == pending.structured_content
                assert ordinary.post('/api/v1/agent-reviews/requests/' + review_id + '/accept').status_code == 200
                outcome = await mcp.call_tool('get_track_review', {'request_id':review_id})
                assert not outcome.is_error and outcome.structured_content['status'] == 'accepted' and outcome.structured_content['result_sequence'] == 1
                updated = await mcp.call_tool('playlist_list', {})
                new_entry = updated.structured_content['entries'][0]['id']
                unchanged = await mcp.call_tool('playlist_reorder', {'entry_ids': [new_entry], 'expected_revision': 3})
                assert not unchanged.is_error and unchanged.structured_content == {'revision': 3, 'changed': False}
                added_second = await mcp.call_tool('playlist_add', {'artifact_id': second_track, 'expected_revision': 3})
                assert not added_second.is_error and added_second.structured_content == {'revision': 4, 'changed': True}
                ids = [item['id'] for item in (await mcp.call_tool('playlist_list', {})).structured_content['entries']]
                reordered = await mcp.call_tool('playlist_reorder', {'entry_ids': ids[::-1], 'expected_revision': 4})
                assert not reordered.is_error and reordered.structured_content == {'revision': 5, 'changed': True}
                assert [item['id'] for item in (await mcp.call_tool('playlist_list', {})).structured_content['entries']] == ids[::-1]
                assert (await mcp.call_tool('playlist_get_entry_policy',{})).structured_content == {'revision':0,'mode':'direct'}
                entry_id = str(uuid4())
                no_change = {'request':{'request_id':entry_id,'expected_revision':5,'action':'reorder','entry_ids':ids[::-1]}}
                receipt = await mcp.call_tool('playlist_request_entry_change',no_change)
                assert not receipt.is_error and receipt.structured_content['status']=='accepted' and receipt.structured_content['changed'] is False
                assert (await mcp.call_tool('playlist_request_entry_change',no_change)).structured_content == receipt.structured_content
                assert (await mcp.call_tool('playlist_get_entry_request',{'request_id':entry_id})).structured_content == receipt.structured_content
                assert ordinary.put('/api/v1/agent-playlist-entries/settings',json={'mode':'review','expected_revision':0}).status_code == 200
                assert (await mcp.call_tool('playlist_remove', {'entry_id':ids[1], 'expected_revision':5})).is_error
                entry_id = str(uuid4())
                change_request = {'request':{'request_id':entry_id,'expected_revision':5,'action':'remove','entry_id':ids[1]}}
                pending = await mcp.call_tool('playlist_request_entry_change',change_request)
                assert not pending.is_error and pending.structured_content['status']=='pending'
                assert ordinary.post('/api/v1/agent-playlist-entries/requests/'+entry_id+'/accept').status_code==200
                result = await mcp.call_tool('playlist_get_entry_request',{'request_id':entry_id})
                assert not result.is_error and result.structured_content['status']=='accepted' and result.structured_content['result_revision']==6
                second_context = await mcp.call_tool('get_track_decision_context', {'artifact_id':second_track})
                add_id = str(uuid4())
                add_request = {'request':{'request_id':add_id,'expected_revision':6,'action':'add','artifact_id':second_track,'expected_sha256':second_context.structured_content['sha256']}}
                proposed = await mcp.call_tool('playlist_request_entry_change',add_request)
                assert not proposed.is_error and proposed.structured_content['status']=='pending'
                assert ordinary.post('/api/v1/agent-playlist-entries/requests/'+add_id+'/accept').status_code==200
                recovered_add = await mcp.call_tool('playlist_get_entry_request',{'request_id':add_id})
                assert not recovered_add.is_error and recovered_add.structured_content['result_revision']==7
                assert (await mcp.call_tool('playlist_request_entry_change',add_request)).structured_content==recovered_add.structured_content
                assert (await mcp.call_tool('playlist_remove', {'entry_id': '../bad', 'expected_revision': 5})).is_error
                assert ordinary.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
                assert (await mcp.call_tool('audio_read_chunk', {'entry_id': new_entry})).is_error
            restricted = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'],
                env={'NEWSRS_AGENT_PLAYLIST_TOKEN': PLAYLIST_TOKEN, 'NEWSRS_AGENT_AUDIO_TOKEN': '',
                     'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}, cwd=backend_dir)
            async with Client(restricted) as mcp:
                assert not (await mcp.call_tool('playlist_list', {})).is_error
                assert not (await mcp.call_tool('playlist_get_rules', {})).is_error
                assert (await mcp.call_tool('playlist_request_rules', {'request':rule_request})).is_error
                assert (await mcp.call_tool('playlist_playback_status', {})).is_error
                denied = await mcp.call_tool('audio_read_chunk', {'entry_id': entry})
                assert denied.is_error and PLAYLIST_TOKEN not in str(denied.content)
                assert (await mcp.call_tool('list_articles', {})).is_error
                assert (await mcp.call_tool('get_lyric', {'document_id': lyric['id']})).is_error
                assert (await mcp.call_tool('get_job', {'job_id': job.id})).is_error
                assert (await mcp.call_tool('track_audio_read_chunk', {'artifact_id':draft_track})).is_error
                assert (await mcp.call_tool('decide_track', {'artifact_id':draft_track,'decision':'rejected','expected_sequence':1,'expected_sha256':'0'*64})).is_error
                assert (await mcp.call_tool('playlist_remove', {'entry_id': entry, 'expected_revision': 3})).is_error
                assert (await mcp.call_tool('list_stream_profiles', {})).is_error
                assert (await mcp.call_tool('create_stream_profile', {'draft': {'name': 'No access', 'platform': 'custom'}})).is_error
            wrong_scope = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'],
                env={'NEWSRS_AGENT_AUDIO_TOKEN': PLAYLIST_TOKEN, 'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}, cwd=backend_dir)
            async with Client(wrong_scope) as mcp:
                denied = await mcp.call_tool('audio_read_chunk', {'entry_id': entry})
                assert denied.is_error and PLAYLIST_TOKEN not in str(denied.content)
            wrong_news = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'],
                env={'NEWSRS_AGENT_NEWS_TOKEN': LYRICS_TOKEN, 'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}, cwd=backend_dir)
            async with Client(wrong_news) as mcp:
                denied = await mcp.call_tool('list_articles', {})
                assert denied.is_error and LYRICS_TOKEN not in str(denied.content)
        asyncio.run(exercise())
    finally:
        process.terminate(); stdout, stderr = process.communicate(timeout=10); engine.dispose()
    assert all(token not in stdout + stderr for token in (PLAYLIST_TOKEN, AUDIO_TOKEN, NEWS_TOKEN, LYRICS_TOKEN, JOBS_TOKEN, WRITE_TOKEN, STREAM_TOKEN, STREAM_WRITE_TOKEN, TRACKS_TOKEN, TRACK_AUDIO_TOKEN, TRACKS_WRITE_TOKEN, SCENES_TOKEN, SCENES_WRITE_TOKEN))
    assert 'test-private-key' not in stdout + stderr
    captured = capfd.readouterr()
    assert 'test-private-key' not in captured.out + captured.err


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix agent transport is Linux-only')
def test_unix_socket_validation_refuses_unsafe_paths_and_tcp_fallback(monkeypatch):
    import tempfile
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', NEWS_TOKEN)
    monkeypatch.delenv('NEWSRS_AGENT_AUDIO_PORT', raising=False)
    seen = []
    monkeypatch.setattr(server.httpx, 'Client', lambda **kw: seen.append(kw))
    with tempfile.TemporaryDirectory(prefix='newsrs-mcp-check-') as directory:
        root = Path(directory)
        private = root / 'private'; private.mkdir(mode=0o700)
        path = private / 'a.sock'
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path)); path.chmod(0o600)
            monkeypatch.setenv('NEWSRS_AGENT_SOCKET', str(path))
            assert server._config('NEWS') == (NEWS_TOKEN, None, str(path))
            path.chmod(0o666)
            with pytest.raises(ToolError): server.list_feeds()
            path.chmod(0o600); private.chmod(0o755)
            with pytest.raises(ToolError): server.list_feeds()
            private.chmod(0o700); root.chmod(0o777)
            with pytest.raises(ToolError): server.list_feeds()
            root.chmod(0o700)
            symlink = private / 'link.sock'; symlink.symlink_to(path)
            monkeypatch.setenv('NEWSRS_AGENT_SOCKET', str(symlink))
            with pytest.raises(ToolError): server.list_feeds()
            alias = root / 'alias'; alias.symlink_to(private, target_is_directory=True)
            monkeypatch.setenv('NEWSRS_AGENT_SOCKET', str(alias / 'a.sock'))
            with pytest.raises(ToolError): server.list_feeds()
            monkeypatch.setenv('NEWSRS_AGENT_SOCKET', str(path))
            monkeypatch.setenv('NEWSRS_AGENT_AUDIO_PORT', '18766')
            with pytest.raises(ToolError): server.list_feeds()
            monkeypatch.delenv('NEWSRS_AGENT_AUDIO_PORT')
            for bad in ('relative.sock', str(private / '..' / 'private' / 'a.sock'), str(private / 'missing.sock')):
                monkeypatch.setenv('NEWSRS_AGENT_SOCKET', bad)
                with pytest.raises(ToolError) as error:
                    server.list_feeds()
                assert NEWS_TOKEN not in str(error.value) and bad not in str(error.value)
    assert seen == []


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix agent transport is Linux-only')
def test_real_stdio_mcp_client_uses_private_unix_agent_socket(tmp_path, monkeypatch):
    import select
    from newsrs.agent_audio_api import TOKENS

    from test_playlist import make_track
    _, engine, queue, spec, ordinary, feed, article, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'mcp-unix-audio')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()['entries'][0]['id']
    audio = (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()
    backend_dir = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    for name in TOKENS.values(): env.pop(name, None)
    env.update(NEWSRS_AGENT_NEWS_TOKEN=NEWS_TOKEN, NEWSRS_AGENT_NEWS_WRITE_TOKEN=NEWS_WRITE_TOKEN,
               NEWSRS_AGENT_PLAYLIST_TOKEN=PLAYLIST_TOKEN, NEWSRS_AGENT_AUDIO_TOKEN=AUDIO_TOKEN)
    process = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'],
        cwd=backend_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert select.select([process.stdout], [], [], 10)[0], 'Server did not report a socket'
        socket_path = Path(process.stdout.readline().strip())
        assert socket_path.name == 'audio.sock'
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Agent server stopped')
            try:
                transport = httpx.HTTPTransport(uds=str(socket_path))
                with httpx.Client(transport=transport, base_url='http://127.0.0.1', timeout=1, trust_env=False) as client:
                    if client.get('/api/v1/feeds', headers={'Authorization': 'Bearer ' + NEWS_TOKEN}).status_code == 200:
                        break
            except httpx.HTTPError:
                time.sleep(.05)
        else: raise AssertionError('Agent server did not start')
        async def exercise():
            options = {'NEWSRS_AGENT_SOCKET': str(socket_path), 'NEWSRS_AGENT_NEWS_TOKEN': NEWS_TOKEN,
                       'NEWSRS_AGENT_NEWS_WRITE_TOKEN': NEWS_WRITE_TOKEN, 'NEWSRS_AGENT_PLAYLIST_TOKEN': PLAYLIST_TOKEN,
                       'NEWSRS_AGENT_AUDIO_TOKEN': AUDIO_TOKEN, 'PYTHONPATH': str(backend_dir)}
            params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options, cwd=backend_dir)
            async with Client(params) as client:
                listing = await client.call_tool('playlist_list', {})
                assert not listing.is_error and listing.structured_content['entries'][0]['id'] == entry
                first = await client.call_tool('audio_read_chunk', {'entry_id': entry, 'length': 128})
                assert not first.is_error and base64.b64decode(first.structured_content['base64']) == audio[:128]
                second = await client.call_tool('audio_read_chunk', {'entry_id': entry, 'offset': 128,
                    'length': 128, 'expected_sha256': first.structured_content['sha256']})
                assert not second.is_error and base64.b64decode(second.structured_content['base64']) == audio[128:256]
                feeds = await client.call_tool('list_feeds', {})
                assert not feeds.is_error and feeds.structured_content['items'][0]['id'] == feed['id']
                current = await client.call_tool('get_article_decision_context', {'article_id': article['id']})
                assert not current.is_error
                context = current.structured_content
                args = {'article_id': article['id'], 'decision': 'rejected',
                        'expected_revision_id': context['revision_id'], 'expected_sequence': context['sequence']}
                changed = await client.call_tool('decide_article', args)
                assert not changed.is_error and changed.structured_content['context']['origin'] == 'agent'
                assert (await client.call_tool('decide_article', args)).is_error
                assert NEWS_TOKEN not in str(changed.content) and NEWS_WRITE_TOKEN not in str(changed.content)
            denied_options = {'NEWSRS_AGENT_SOCKET': str(socket_path), 'NEWSRS_AGENT_NEWS_WRITE_TOKEN': NEWS_TOKEN,
                              'PYTHONPATH': str(backend_dir)}
            denied_params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=denied_options, cwd=backend_dir)
            async with Client(denied_params) as client:
                denied = await client.call_tool('decide_article', args)
                assert denied.is_error and NEWS_TOKEN not in str(denied.content)
        asyncio.run(exercise())
        assert ordinary.get(f"/api/v1/articles/{article['id']}/history").json()['decisions'][-1]['origin'] == 'agent'
    finally:
        process.terminate()
        try: out, err = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill(); out, err = process.communicate(timeout=5)
        engine.dispose()
        assert all(token not in out + err for token in (NEWS_TOKEN, NEWS_WRITE_TOKEN, PLAYLIST_TOKEN, AUDIO_TOKEN))
