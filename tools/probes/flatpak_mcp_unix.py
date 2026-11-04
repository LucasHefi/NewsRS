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
from newsrs.models import Feed, Article
from newsrs.article_revisions import ensure_current_revision
from sqlalchemy.orm import Session
from uuid import uuid4

with tempfile.TemporaryDirectory(prefix='newsrs-mcp-sandbox-') as directory:
    os.environ['NEWSRS_DATA_DIR'] = directory
    token, write_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    lyric_tokens = (secrets.token_urlsafe(32), secrets.token_urlsafe(32)) if os.environ.get('NEWSRS_PROBE_LYRIC_WRITE') == '1' else ()
    upgrade_database(Path(directory) / 'newsrs.sqlite3')
    engine = create_sqlite_engine(Path(directory) / 'newsrs.sqlite3')
    with Session(engine) as session:
        feed = Feed(title='Syntetický zdroj', url='https://example.org/rss')
        session.add(feed); session.flush(); identifier = feed.id
        article = Article(feed_id=identifier, identity_key='a' * 64, title='Fiktivní zpráva')
        session.add(article); session.flush(); ensure_current_revision(session, article)
        article_id = article.id; session.commit()
    engine.dispose()
    env = os.environ.copy(); env['NEWSRS_AGENT_NEWS_TOKEN'] = token
    env['NEWSRS_AGENT_NEWS_WRITE_TOKEN'] = write_token
    if lyric_tokens:
        env['NEWSRS_AGENT_LYRICS_TOKEN'], env['NEWSRS_AGENT_LYRICS_WRITE_TOKEN'] = lyric_tokens
    env.pop('NEWSRS_AGENT_AUDIO_PORT', None); env.pop('NEWSRS_AGENT_SOCKET', None)
    process = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'], env=env,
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
            params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options)
            async with Client(params) as client:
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
                if any(secret in str(response.content) + str(changed.content) for secret in (token, write_token)):
                    raise RuntimeError('token exposed')
        asyncio.run(exercise())
    finally:
        process.terminate()
        try: out, err = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill(); out, err = process.communicate(timeout=5)
        if any(secret in out + err for secret in (token, write_token, *lyric_tokens)): raise RuntimeError('token exposed')
print('MCP_UNIX_OK', flush=True)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--run-synthetic-local', action='store_true')
    parser.add_argument('--check-lyric-write', action='store_true')
    args = parser.parse_args()
    if not args.run_synthetic_local: parser.error('Pass --run-synthetic-local.')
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
        command += ['--command=python3', APP, '-c', SCRIPT]
        result = subprocess.run(command, env=env, capture_output=True, text=True,
                                check=True, timeout=60)
        if result.stdout.strip() != 'MCP_UNIX_OK': raise RuntimeError('Unexpected test result')
    print(json.dumps({'bundle_sha256': digest, 'packaged_agent_and_mcp': True, 'private_unix_socket': True,
                      'synthetic_feed_and_versioned_decision': True, 'lyric_creation_edit_history_and_replay':args.check_lyric_write, 'isolated_network': True, 'disposable_installation': True,
                      'system_installation': False, 'actual_obs_started': False}))


if __name__ == '__main__': main()
