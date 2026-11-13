#!/usr/bin/env python3
"""Exercise the packaged MCP and agent processes over a private Unix socket inside Flatpak."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

APP = 'io.github.LucasHefi.NewsRS'
SCRIPT = r'''
import asyncio, os, select, secrets, subprocess, sys, tempfile, time
import httpx
from pathlib import Path
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs.migrate import upgrade_database
from newsrs.db import create_sqlite_engine
from newsrs.models import Feed, Article, PromptTemplate, PromptRevision
from newsrs.article_revisions import ensure_current_revision
from sqlalchemy.orm import Session
from sqlalchemy import text
from uuid import uuid4

with tempfile.TemporaryDirectory(prefix='newsrs-mcp-sandbox-') as directory:
    os.environ['NEWSRS_DATA_DIR'] = directory
    token, write_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    lyric_tokens = (secrets.token_urlsafe(32), secrets.token_urlsafe(32)) if os.environ.get('NEWSRS_PROBE_LYRIC_WRITE') == '1' else ()
    job_tokens = tuple(secrets.token_urlsafe(32) for _ in range(3)) if os.environ.get('NEWSRS_PROBE_JOB_WRITE') == '1' else ()
    track_tokens = tuple(secrets.token_urlsafe(32) for _ in range(3)) if os.environ.get('NEWSRS_PROBE_TRACK_REVIEW') == '1' else ()
    scene_tokens = tuple(secrets.token_urlsafe(32) for _ in range(2)) if os.environ.get('NEWSRS_PROBE_SCENES') == '1' else ()
    prompt_token = secrets.token_urlsafe(32) if os.environ.get('NEWSRS_PROBE_PROMPTS') == '1' else None
    upgrade_database(Path(directory) / 'newsrs.sqlite3')
    engine = create_sqlite_engine(Path(directory) / 'newsrs.sqlite3')
    with Session(engine) as session:
        # Newer builds require an explicit local direct policy for the legacy
        # scene tools exercised here; older packages do not have this table.
        if scene_tokens and session.execute(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_scene_library_policy'")).first():
            session.execute(text("INSERT INTO agent_scene_library_policy(id,revision,mode) VALUES(1,1,'direct')"))
        feed = Feed(title='Syntetický zdroj', url='https://example.org/rss')
        session.add(feed); session.flush(); identifier = feed.id
        article = Article(feed_id=identifier, identity_key='a' * 64, title='Fiktivní zpráva')
        session.add(article); session.flush(); ensure_current_revision(session, article)
        if prompt_token:
            prompt=PromptTemplate(name='Zkušební šablona',enabled=True)
            session.add(prompt);session.flush();prompt_id=prompt.id
            session.add_all([PromptRevision(template_id=prompt_id,sequence=1,instruction='Původní instrukce'),
                             PromptRevision(template_id=prompt_id,sequence=2,instruction='Aktuální instrukce')])
        article_id = article.id; session.commit()
    engine.dispose()
    env = os.environ.copy(); env['NEWSRS_AGENT_NEWS_TOKEN'] = token
    env['NEWSRS_AGENT_NEWS_WRITE_TOKEN'] = write_token
    if lyric_tokens:
        env['NEWSRS_AGENT_LYRICS_TOKEN'], env['NEWSRS_AGENT_LYRICS_WRITE_TOKEN'] = lyric_tokens
    if job_tokens:
        env['NEWSRS_AGENT_JOBS_TOKEN'], env['NEWSRS_AGENT_JOBS_WRITE_TOKEN'], env['NEWSRS_AGENT_JOBS_CANCEL_TOKEN'] = job_tokens
        env['NEWSRS_MUSIC_WORKER_MODE'] = 'external'
    if track_tokens:
        env['NEWSRS_AGENT_TRACKS_TOKEN'], env['NEWSRS_AGENT_TRACK_AUDIO_TOKEN'], env['NEWSRS_AGENT_TRACKS_WRITE_TOKEN'] = track_tokens
    if scene_tokens:
        env['NEWSRS_AGENT_SCENES_TOKEN'], env['NEWSRS_AGENT_SCENES_WRITE_TOKEN'] = scene_tokens
    if prompt_token:
        env['NEWSRS_AGENT_PROMPTS_TOKEN'] = prompt_token
    env.pop('NEWSRS_AGENT_AUDIO_PORT', None); env.pop('NEWSRS_AGENT_SOCKET', None)
    # Fake only model availability and terms in this disposable test process;
    # no model is downloaded, started, or verified by this packaging probe.
    bootstrap = """from contextlib import nullcontext
from types import SimpleNamespace
from newsrs import music_api
music_api.license_for_model=lambda session,model:True
music_api.runtime_for_model=lambda model:SimpleNamespace(model_id=model)
music_api.verified_runtime=lambda runtime:nullcontext()
import runpy,sys
sys.argv=['newsrs.agent_audio_api','--unix']
runpy.run_module('newsrs.agent_audio_api',run_name='__main__')"""
    service_args = [sys.executable, '-c', bootstrap] if job_tokens else [sys.executable, '-m', 'newsrs.agent_audio_api', '--unix']
    process = subprocess.Popen(service_args, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        if not select.select([process.stdout], [], [], 10)[0]: raise RuntimeError('socket not reported')
        path = process.stdout.readline().strip()
        if not path.startswith('/'): raise RuntimeError('invalid socket path')
        for _ in range(100):
            if process.poll() is not None: raise RuntimeError('agent stopped')
            try:
                with httpx.Client(transport=httpx.HTTPTransport(uds=path), base_url='http://127.0.0.1',
                                  timeout=1, trust_env=False) as client:
                    if client.get('/api/v1/feeds', headers={'Authorization': 'Bearer ' + token}).status_code == 200:
                        break
            except httpx.HTTPError:
                time.sleep(.05)
        else: raise RuntimeError('agent did not become ready')
        async def exercise():
            options = {'PYTHONPATH': '/app/lib/newsrs/python', 'NEWSRS_AGENT_SOCKET': path,
                       'NEWSRS_AGENT_NEWS_TOKEN': token, 'NEWSRS_AGENT_NEWS_WRITE_TOKEN': write_token}
            if lyric_tokens:
                options.update(NEWSRS_AGENT_LYRICS_TOKEN=lyric_tokens[0], NEWSRS_AGENT_LYRICS_WRITE_TOKEN=lyric_tokens[1])
            if job_tokens:
                options.update(NEWSRS_AGENT_JOBS_TOKEN=job_tokens[0], NEWSRS_AGENT_JOBS_WRITE_TOKEN=job_tokens[1], NEWSRS_AGENT_JOBS_CANCEL_TOKEN=job_tokens[2])
            if track_tokens:
                options.update(NEWSRS_AGENT_TRACKS_TOKEN=track_tokens[0], NEWSRS_AGENT_TRACK_AUDIO_TOKEN=track_tokens[1], NEWSRS_AGENT_TRACKS_WRITE_TOKEN=track_tokens[2])
            if scene_tokens:
                options.update(NEWSRS_AGENT_SCENES_TOKEN=scene_tokens[0], NEWSRS_AGENT_SCENES_WRITE_TOKEN=scene_tokens[1])
            if prompt_token:
                options['NEWSRS_AGENT_PROMPTS_TOKEN']=prompt_token
            params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options)
            async with Client(params) as client:
                if prompt_token:
                    found=await client.call_tool('list_prompts',{'query':'Zkušební'})
                    detail=await client.call_tool('get_prompt',{'prompt_id':prompt_id})
                    older=await client.call_tool('list_prompt_revisions',{'prompt_id':prompt_id,'limit':1,'offset':1})
                    if (found.is_error or found.structured_content['items'][0]['id']!=prompt_id
                            or detail.is_error or detail.structured_content['current']['instruction']!='Aktuální instrukce'
                            or older.is_error or older.structured_content['items'][0]['instruction']!='Původní instrukce'
                            or older.structured_content['items'][0]['prompt_id']!=prompt_id):raise RuntimeError('MCP prompt read failed')
                    with httpx.Client(transport=httpx.HTTPTransport(uds=path),base_url='http://127.0.0.1',trust_env=False) as scoped:
                        if scoped.get('/api/v1/prompts',headers={'Authorization':'Bearer '+token}).status_code!=403:raise RuntimeError('Prompt scopes not separated')
                if scene_tokens:
                    scene_id=str(uuid4())
                    data={'name':'Testovací scéna','items':[],'overlays':[],'text_layers':[{'content':'Testovací titulek'}], 'transition':'cut','confirmed':True}
                    created=await client.call_tool('create_scene',{'scene_id':scene_id,'scene':data})
                    if created.is_error or created.structured_content['revision']!=1:raise RuntimeError('MCP scene creation failed')
                    update={**data,'name':'Aktualizovaná scéna','expected_revision':1}
                    changed_scene=await client.call_tool('update_scene',{'scene_id':scene_id,'scene':update})
                    if changed_scene.is_error or changed_scene.structured_content['revision']!=2:raise RuntimeError('MCP scene update failed')
                    if not (await client.call_tool('update_scene',{'scene_id':scene_id,'scene':update})).is_error:raise RuntimeError('MCP accepted stale scene')
                    found=await client.call_tool('get_scene',{'scene_id':scene_id})
                    if found.is_error or found.structured_content['text_layers'][0]['content']!='Testovací titulek':raise RuntimeError('MCP scene read failed')
                    from newsrs.visual_media import scene_history
                    scene_engine=create_sqlite_engine(Path(directory)/'newsrs.sqlite3')
                    with Session(scene_engine) as session:
                        if [row['origin'] for row in scene_history(scene_id,session,200,0)] != ['agent','agent']:raise RuntimeError('Scene provenance missing')
                    scene_engine.dispose()
                    with httpx.Client(transport=httpx.HTTPTransport(uds=path),base_url='http://127.0.0.1',trust_env=False) as scoped:
                        if scoped.get('/api/v1/scenes',headers={'Authorization':'Bearer '+scene_tokens[1]}).status_code != 403:raise RuntimeError('Scene scopes not separated')
                response = await client.call_tool('list_feeds', {})
                if response.is_error or response.structured_content['items'][0]['id'] != identifier:
                    raise RuntimeError('MCP request failed')
                current = await client.call_tool('get_article_decision_context', {'article_id': article_id})
                if current.is_error: raise RuntimeError('MCP context failed')
                context = current.structured_content
                payload = {'article_id': article_id, 'decision': 'selected',
                           'expected_revision_id': context['revision_id'], 'expected_sequence': context['sequence']}
                changed = await client.call_tool('decide_article', payload)
                if changed.is_error or changed.structured_content['context']['origin'] != 'agent':
                    raise RuntimeError('MCP decision failed')
                if not (await client.call_tool('decide_article', payload)).is_error:
                    raise RuntimeError('MCP accepted a stale decision')
                if lyric_tokens:
                    create_args = {'article_id':article_id,'article_revision_id':context['revision_id'],
                                   'request_key':str(uuid4()),'title':'Testovací text','body':'Fiktivní sloka'}
                    created = await client.call_tool('create_lyric_draft', create_args)
                    if created.is_error or not created.structured_content['created']: raise RuntimeError('MCP lyric creation failed')
                    info = created.structured_content; document_id = info['document_id']
                    again = await client.call_tool('create_lyric_draft', create_args)
                    if again.is_error or again.structured_content['created'] or again.structured_content['document_id'] != document_id:
                        raise RuntimeError('MCP lyric replay failed')
                    edit_args = {'document_id':document_id,'expected_revision_id':info['original_revision_id'],
                                 'title':'Testovací text','body':'Upravená sloka'}
                    updated = await client.call_tool('edit_lyric_draft', edit_args)
                    if updated.is_error or not updated.structured_content['changed'] or updated.structured_content['status'] != 'draft':
                        raise RuntimeError('MCP lyric update failed')
                    if not (await client.call_tool('edit_lyric_draft', edit_args)).is_error: raise RuntimeError('MCP accepted a stale lyric edit')
                    detail = await client.call_tool('get_lyric', {'document_id':document_id})
                    history = await client.call_tool('list_lyric_revisions', {'document_id':document_id})
                    if detail.is_error or detail.structured_content['origin'] != 'agent' or history.is_error or len(history.structured_content['items']) != 2:
                        raise RuntimeError('MCP lyric provenance failed')
                    if job_tokens:
                        # The operator's approval remains separate from agent write scope.
                        from newsrs.lyrics import approve_lyric, ApproveInput
                        approval_engine=create_sqlite_engine(Path(directory) / 'newsrs.sqlite3')
                        with Session(approval_engine) as session:
                            approved=approve_lyric(document_id, ApproveInput(expected_revision_id=updated.structured_content['revision_id']), session)
                        approval_engine.dispose()
                        request={'request':{'request_key':str(uuid4()),'lyric_document_id':document_id,
                                            'lyric_revision_id':approved.current.id,'duration_seconds':10,'steps':8}}
                        queued=await client.call_tool('enqueue_music_job',request)
                        if queued.is_error or not queued.structured_content['created']: raise RuntimeError('MCP enqueue failed')
                        job_id=queued.structured_content['job_id']
                        if (await client.call_tool('enqueue_music_job',request)).structured_content['created']: raise RuntimeError('MCP duplicated job')
                        status=await client.call_tool('get_job_control_context',{'job_id':job_id})
                        if status.is_error or status.structured_content['sequence']!=1: raise RuntimeError('MCP job context failed')
                        cancel={'job_id':job_id,'expected_status':'queued','expected_sequence':1}
                        result=await client.call_tool('cancel_music_job',cancel)
                        if result.is_error or result.structured_content['status']!='cancelled': raise RuntimeError('MCP cancel failed')
                        if not (await client.call_tool('cancel_music_job',cancel)).is_error: raise RuntimeError('MCP accepted stale cancel')
                        if os.environ.get('NEWSRS_PROBE_JOB_RETRY')=='1':
                            retry_request={'request':{**request['request'],'request_key':str(uuid4())}}
                            parent=(await client.call_tool('enqueue_music_job',retry_request)).structured_content['job_id']
                            from newsrs.job_queue import JobQueue
                            retry_engine=create_sqlite_engine(Path(directory)/'newsrs.sqlite3')
                            try:
                                retry_queue=JobQueue(retry_engine); lease=retry_queue.claim()
                                if lease.job.id!=parent:raise RuntimeError('Unexpected queued test job')
                                retry_queue.fail(parent,lease.token,'worker_error')
                            finally:retry_engine.dispose()
                            failed=await client.call_tool('get_job_control_context',{'job_id':parent})
                            if failed.is_error or failed.structured_content['status']!='failed':raise RuntimeError('Failed job unavailable')
                            retry={'job_id':parent,'request_key':str(uuid4()),'expected_status':'failed',
                                   'expected_sequence':failed.structured_content['sequence']}
                            first=await client.call_tool('retry_music_job',retry)
                            if first.is_error or not first.structured_content['created'] or first.structured_content['parent_job_id']!=parent:
                                raise RuntimeError('MCP retry failed')
                            again=await client.call_tool('retry_music_job',retry)
                            if again.is_error or again.structured_content['created'] or again.structured_content['job_id']!=first.structured_content['job_id']:
                                raise RuntimeError('MCP retry replay failed')
                            if not (await client.call_tool('retry_music_job',{**retry,'expected_sequence':1})).is_error:
                                raise RuntimeError('MCP accepted stale retry')
                            child=await client.call_tool('get_job',{'job_id':first.structured_content['job_id']})
                            if child.is_error or child.structured_content['retry_of_job_id']!=parent or child.structured_content['queue_origin']!='agent':
                                raise RuntimeError('MCP retry provenance failed')
                        if track_tokens:
                            import wave,hashlib,base64
                            from newsrs.job_queue import JobQueue,JobSpec
                            fixture_engine=create_sqlite_engine(Path(directory)/'newsrs.sqlite3')
                            queue=JobQueue(fixture_engine)
                            fixture,_=queue.enqueue('synthetic-track',JobSpec(approved.current.id,'yue2','test',10,42))
                            lease=queue.claim()
                            folder=Path(directory)/'music-artifacts';folder.mkdir(mode=0o700,exist_ok=True)
                            audio=folder/(fixture.id+'.wav')
                            with wave.open(str(audio),'wb') as output:
                                output.setnchannels(2);output.setsampwidth(2);output.setframerate(48000);output.writeframes(b'\0\0\0\0'*100)
                            raw=audio.read_bytes();digest=hashlib.sha256(raw).hexdigest()
                            queue.finish_artifact(fixture.id,lease.token,digest,{'bytes':len(raw),'frames':100,'sample_rate':48000,'channels':2,'sample_width':2})
                            fixture_engine.dispose()
                            context=await client.call_tool('get_track_decision_context',{'artifact_id':fixture.id})
                            chunk=await client.call_tool('track_audio_read_chunk',{'artifact_id':fixture.id})
                            if context.is_error or chunk.is_error or context.structured_content['sha256']!=digest or base64.b64decode(chunk.structured_content['base64'])!=raw:
                                raise RuntimeError('MCP track review failed')
                            decision={'artifact_id':fixture.id,'decision':'approved','expected_sequence':0,'expected_sha256':digest}
                            result=await client.call_tool('decide_track',decision)
                            if result.is_error or result.structured_content['decision']!='approved':raise RuntimeError('MCP track approval failed')
                            if not (await client.call_tool('decide_track',decision)).is_error:raise RuntimeError('MCP accepted stale decision')
                if any(secret in str(response.content) + str(changed.content) for secret in (token, write_token)):
                    raise RuntimeError('token exposed')
        asyncio.run(exercise())
    finally:
        process.terminate()
        try: out, err = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill(); out, err = process.communicate(timeout=5)
        if any(secret in out + err for secret in (token, write_token, *lyric_tokens, *job_tokens, *track_tokens, *scene_tokens, *((prompt_token,) if prompt_token else ()))): raise RuntimeError('token exposed')
print('MCP_UNIX_OK', flush=True)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--run-synthetic-local', action='store_true')
    parser.add_argument('--check-lyric-write', action='store_true')
    parser.add_argument('--check-job-write', action='store_true')
    parser.add_argument('--check-track-review', action='store_true')
    parser.add_argument('--check-retry', action='store_true')
    parser.add_argument('--check-scenes', action='store_true')
    parser.add_argument('--check-prompts', action='store_true')
    args = parser.parse_args()
    if not args.run_synthetic_local: parser.error('Pass --run-synthetic-local.')
    if args.check_job_write and not args.check_lyric_write: parser.error('Job checks require --check-lyric-write.')
    if args.check_retry and (not args.check_job_write or args.check_track_review): parser.error('Retry requires job checks and a separate track-review run.')
    if args.check_track_review and not args.check_job_write: parser.error('Track checks require --check-job-write.')
    bundle = args.bundle.resolve(strict=True)
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    if not re.fullmatch('[a-f0-9]{64}', args.expected_sha256) or digest != args.expected_sha256:
        parser.error('Bundle hash does not match.')
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-mcp-') as directory:
        root = Path(directory)
        names = ('home', 'data', 'config', 'cache', 'runtime', 'installation')
        home, data, config, cache, runtime, installation = (root / name for name in names)
        for path in (home, data, config, cache, runtime, installation): path.mkdir(mode=0o700)
        env = {'HOME': str(home), 'XDG_DATA_HOME': str(data), 'XDG_CONFIG_HOME': str(config),
               'XDG_CACHE_HOME': str(cache), 'XDG_RUNTIME_DIR': str(runtime), 'FLATPAK_USER_DIR': str(installation),
               'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent', 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
        subprocess.run(['flatpak', 'install', '--user', '--bundle', '--noninteractive', '--no-related', '--no-deps',
                        '--assumeyes', str(bundle)], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                       check=True, timeout=90)
        location = subprocess.run(['flatpak', 'info', '--user', '--show-location', APP, 'prototype'], env=env,
                                  capture_output=True, text=True, check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(installation.resolve()):
            raise RuntimeError('Unexpected installation location')
        command = ['flatpak', 'run', '--user', '--branch=prototype', '--sandbox', '--no-session-bus',
                   '--unshare=network', '--nodevice=all', '--env=PYTHONPATH=/app/lib/newsrs/python']
        if args.check_lyric_write: command.append('--env=NEWSRS_PROBE_LYRIC_WRITE=1')
        if args.check_job_write: command.append('--env=NEWSRS_PROBE_JOB_WRITE=1')
        if args.check_track_review: command.append('--env=NEWSRS_PROBE_TRACK_REVIEW=1')
        if args.check_retry: command.append('--env=NEWSRS_PROBE_JOB_RETRY=1')
        if args.check_scenes: command.append('--env=NEWSRS_PROBE_SCENES=1')
        if args.check_prompts: command.append('--env=NEWSRS_PROBE_PROMPTS=1')
        command += ['--command=python3', APP, '-c', SCRIPT]
        result = subprocess.run(command, env=env, capture_output=True, text=True,
                                check=True, timeout=60)
        if result.stdout.strip() != 'MCP_UNIX_OK': raise RuntimeError('Unexpected test result')
    print(json.dumps({'bundle_sha256': digest, 'packaged_agent_and_mcp': True, 'private_unix_socket': True,
                      'synthetic_feed_and_versioned_decision': True, 'lyric_creation_edit_history_and_replay':args.check_lyric_write,
                      'job_queue_replay_and_cancel':args.check_job_write, 'job_retry_and_replay':args.check_retry, 'model_and_terms_simulated':args.check_job_write,
                      'track_review_and_approval':args.check_track_review,
                      'scene_creation_update_scope_and_provenance':args.check_scenes,
                      'prompt_current_history_and_scope':args.check_prompts,
                      'isolated_network': True, 'disposable_installation': True,
                      'system_installation': False, 'actual_obs_started': False}))


if __name__ == '__main__': main()
