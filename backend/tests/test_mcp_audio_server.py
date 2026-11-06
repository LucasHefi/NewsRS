import asyncio
import base64
import hashlib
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
STREAM_TOKEN = 's' * 43
STREAM_WRITE_TOKEN = 't' * 43
SCENES_TOKEN = 'h' * 43
SCENES_WRITE_TOKEN = 'i' * 43
PROMPTS_TOKEN = 'r' * 43
ID = '00000000-0000-0000-0000-000000000001'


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
    _, engine, queue, _, _, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
    env = os.environ.copy(); env.update(NEWSRS_AGENT_JOBS_TOKEN=JOBS_TOKEN,
        NEWSRS_AGENT_JOBS_WRITE_TOKEN=JOBS_WRITE_TOKEN, NEWSRS_AGENT_JOBS_CANCEL_TOKEN=JOBS_CANCEL_TOKEN,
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
                   'NEWSRS_AGENT_JOBS_CANCEL_TOKEN': JOBS_CANCEL_TOKEN, 'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}
        options['NEWSRS_MCP_ALLOWED_SCOPES'] = 'JOBS,JOBS_WRITE,JOBS_CANCEL'
        params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options, cwd=backend_dir)
        async def exercise():
            async with Client(params) as mcp:
                tools = {t.name:t for t in (await mcp.list_tools()).tools}
                assert 'list_feeds' not in tools and 'playlist_remove' not in tools
                assert tools['get_job_control_context'].annotations.read_only_hint is True
                assert tools['enqueue_music_job'].annotations.read_only_hint is False
                assert tools['cancel_music_job'].annotations.destructive_hint is True
                args={'request':{'request_key':str(uuid4()),'lyric_document_id':lyric['id'],
                                 'lyric_revision_id':lyric['current']['id'],'model':'yue2-3b-q8_0',
                                 'style':'fiktivní','duration_seconds':10,'steps':8}}
                first=await mcp.call_tool('enqueue_music_job',args)
                assert not first.is_error and first.structured_content['created']
                job_id=first.structured_content['job_id']
                queued = await mcp.call_tool('list_jobs', {'status':'queued', 'lyric_document_id':lyric['id']})
                assert not queued.is_error and [job['id'] for job in queued.structured_content['items']] == [job_id]
                assert (await mcp.call_tool('list_jobs', {'status':'failed'})).structured_content['items'] == []
                assert (await mcp.call_tool('list_jobs', {'lyric_document_id':'invalid'})).is_error
                assert not (await mcp.call_tool('enqueue_music_job',args)).structured_content['created']
                assert (await mcp.call_tool('enqueue_music_job',{'request':{**args['request'],'seed':43}})).is_error
                assert (await mcp.call_tool('get_job',{'job_id':job_id})).structured_content['queue_origin']=='agent'
                context=(await mcp.call_tool('get_job_control_context',{'job_id':job_id})).structured_content
                assert context=={'job_id':job_id,'status':'queued','sequence':1}
                cancel={'job_id':job_id,'expected_status':context['status'],'expected_sequence':context['sequence']}
                result=await mcp.call_tool('cancel_music_job',cancel)
                assert not result.is_error and result.structured_content=={'job_id':job_id,'status':'cancelled','sequence':2,'changed':True}
                assert (await mcp.call_tool('list_jobs', {'status':'queued'})).structured_content['items'] == []
                assert [job['id'] for job in (await mcp.call_tool('list_jobs', {'status':'cancelled', 'lyric_document_id':lyric['id']})).structured_content['items']] == [job_id]
                assert (await mcp.call_tool('cancel_music_job',cancel)).is_error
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
                invalid=await mcp.call_tool('enqueue_music_job',{'request':{**args['request'],'seed':True,'style':'soukromý-test'}})
                assert invalid.is_error and 'soukromý-test' not in str(invalid.content)
        asyncio.run(exercise())
    finally:
        process.terminate(); stdout,stderr=process.communicate(timeout=10); engine.dispose()
    assert all(token not in stdout+stderr for token in (JOBS_TOKEN,JOBS_WRITE_TOKEN,JOBS_CANCEL_TOKEN))


def test_real_stdio_mcp_client_reassembles_approved_audio(tmp_path, monkeypatch, capfd):
    from test_playlist import make_track
    from test_visual_media import upload
    from sqlalchemy.orm import Session
    from newsrs.models import Article
    from newsrs.article_revisions import ensure_current_revision
    _, engine, queue, spec, ordinary, feed, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    with Session(engine) as session:
        candidate = Article(feed_id=feed['id'], identity_key='b' * 64, title='Výběr agenta')
        session.add(candidate); session.flush(); ensure_current_revision(session, candidate)
        candidate_id = candidate.id; session.commit()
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
        NEWSRS_AGENT_TRACK_AUDIO_TOKEN=TRACK_AUDIO_TOKEN, NEWSRS_AGENT_TRACKS_WRITE_TOKEN=TRACKS_WRITE_TOKEN)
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
                       'NEWSRS_AGENT_SCENES_TOKEN': SCENES_TOKEN, 'NEWSRS_AGENT_SCENES_WRITE_TOKEN': SCENES_WRITE_TOKEN, 'NEWSRS_AGENT_PROMPTS_TOKEN': PROMPTS_TOKEN,
                       'NEWSRS_AGENT_NEWS_TOKEN': NEWS_TOKEN, 'NEWSRS_AGENT_LYRICS_TOKEN': LYRICS_TOKEN, 'NEWSRS_AGENT_JOBS_TOKEN': JOBS_TOKEN,
                       'NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN': WRITE_TOKEN, 'NEWSRS_AGENT_NEWS_WRITE_TOKEN': NEWS_WRITE_TOKEN, 'NEWSRS_AGENT_LYRICS_WRITE_TOKEN': LYRICS_WRITE_TOKEN, 'NEWSRS_AGENT_STREAM_SETTINGS_TOKEN': STREAM_TOKEN,
                       'NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN': STREAM_WRITE_TOKEN,
                       'NEWSRS_AGENT_TRACKS_TOKEN':TRACKS_TOKEN, 'NEWSRS_AGENT_TRACK_AUDIO_TOKEN':TRACK_AUDIO_TOKEN,
                       'NEWSRS_AGENT_TRACKS_WRITE_TOKEN':TRACKS_WRITE_TOKEN,
                       'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}
            params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options, cwd=backend_dir)
            async with Client(params) as mcp:
                listed = await mcp.list_tools()
                assert {tool.name for tool in listed.tools} == {'list_prompts', 'get_prompt', 'list_prompt_revisions', 'playlist_list', 'playlist_add', 'playlist_remove', 'playlist_reorder', 'audio_read_chunk', 'list_feeds', 'list_articles', 'get_article_decision_context', 'decide_article', 'list_lyrics', 'get_lyric', 'list_lyric_revisions', 'create_lyric_draft', 'edit_lyric_draft', 'list_jobs', 'get_job', 'enqueue_music_job', 'get_job_control_context', 'retry_music_job', 'cancel_music_job', 'list_tracks', 'get_track_decision_context', 'decide_track', 'track_audio_read_chunk', 'list_scenes', 'get_scene', 'list_scene_revisions', 'get_scene_revision', 'create_scene', 'update_scene', 'list_stream_capabilities', 'list_stream_profiles', 'get_stream_profile', 'validate_stream_profile', 'create_stream_profile', 'update_stream_profile', 'preview_stream_profile_apply', 'apply_stream_profile'}
                prompts = await mcp.call_tool('list_prompts', {'query':'MCP', 'limit':1})
                assert not prompts.is_error and prompts.structured_content['items'][0]['id'] == prompt['id']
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
                assert (await mcp.call_tool('playlist_remove', {'entry_id': '../bad', 'expected_revision': 5})).is_error
                assert ordinary.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
                assert (await mcp.call_tool('audio_read_chunk', {'entry_id': new_entry})).is_error
            restricted = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'],
                env={'NEWSRS_AGENT_PLAYLIST_TOKEN': PLAYLIST_TOKEN, 'NEWSRS_AGENT_AUDIO_TOKEN': '',
                     'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}, cwd=backend_dir)
            async with Client(restricted) as mcp:
                assert not (await mcp.call_tool('playlist_list', {})).is_error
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
