import asyncio
import base64
from hashlib import sha256
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import pytest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from mcp import Client
from mcp.client.stdio import StdioServerParameters
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue
from test_orphan_results import make_job, write_wav
from test_playlist import make_track
from newsrs.music_lock import quiet_music
from newsrs.agent_orphan_results import Page, Partials

TOKEN = 'O' * 43
AUDIO = 'A' * 43

def test_catalog_rejects_conflicting_pages():
    with pytest.raises(ValueError):
        Page.model_validate({'items': [], 'scanned': 0, 'offset': 0, 'next_offset': 100, 'truncated': False})
    with pytest.raises(ValueError):
        Partials.model_validate({'items': [{'id': 'a' * 64, 'file_state': 'candidate'}] * 2, 'truncated': False})

def test_snapshot_capacity_expiry_and_scope(tmp_path, monkeypatch):
    from newsrs import agent_orphan_snapshot as snapshots
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN', TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_ORPHAN_RESULTS_AUDIO_TOKEN', AUDIO)
    clock = [100.0]; monkeypatch.setattr(snapshots, 'monotonic', lambda: clock[0])
    api = client(); first = str(uuid4()); second = str(uuid4()); third = str(uuid4())
    try:
        job, lease = make_job(queue, spec, 'snapshot-capacity')
        path = write_wav(tmp_path, job.id); queue.fail(job.id, lease.token, 'worker_error')
        proposal = lambda key: {'snapshot_id': key, 'job_id': job.id, 'partial_id': None}
        url = '/api/v1/orphan-snapshots'
        assert api.post(url, json=proposal(first), headers=auth(TOKEN)).status_code == 403
        a = api.post(url, json=proposal(first), headers=auth(AUDIO)); assert a.status_code == 200
        b = api.post(url, json=proposal(second), headers=auth(AUDIO)); assert b.status_code == 200
        assert api.post(url, json=proposal(third), headers=auth(AUDIO)).status_code == 429
        assert api.get(f'{url}/{first}/chunk', params={'expected_sha256': '0'*64}, headers=auth(AUDIO)).status_code == 409
        assert path.exists() and queue.get(job.id).status == 'failed'
        clock[0] += snapshots.TTL - 1
        assert api.get(f'{url}/{first}/chunk', params={'expected_sha256':a.json()['sha256']}, headers=auth(AUDIO)).status_code == 200
        clock[0] += 2
        assert api.get(f'{url}/{first}', headers=auth(AUDIO)).status_code == 200
        assert api.get(f'{url}/{second}', headers=auth(AUDIO)).status_code == 404
        clock[0] += snapshots.TTL
        assert api.get(f'{url}/{first}', headers=auth(AUDIO)).status_code == 404
        assert api.post(url, json=proposal(third), headers=auth(AUDIO)).status_code == 200
        assert api.delete(f'{url}/{third}', headers=auth(AUDIO)).json() == {'released': True}
        assert api.delete(f'{url}/{third}', headers=auth(AUDIO)).json() == {'released': False}
    finally:
        api.close(); engine.dispose()

def test_snapshot_concurrent_replay_exposes_preparing(tmp_path, monkeypatch):
    from newsrs import agent_orphan_snapshot as snapshots
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_ORPHAN_RESULTS_AUDIO_TOKEN', AUDIO)
    api = client(); entered = Event(); release = Event()
    original = snapshots.orphan_results.download_unregistered
    def delayed(*args, **kwargs):
        entered.set()
        if not release.wait(10): raise AssertionError('Test timed out')
        return original(*args, **kwargs)
    monkeypatch.setattr(snapshots.orphan_results, 'download_unregistered', delayed)
    try:
        job, lease = make_job(queue, spec, 'snapshot-concurrent')
        write_wav(tmp_path, job.id); queue.fail(job.id, lease.token, 'worker_error')
        key = str(uuid4()); url = '/api/v1/orphan-snapshots'
        proposal = {'snapshot_id': key, 'job_id': job.id, 'partial_id': None}
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(api.post, url, json=proposal, headers=auth(AUDIO))
            try:
                assert entered.wait(10)
                assert api.get(f'{url}/{key}', headers=auth(AUDIO)).json()['status'] == 'preparing'
                assert api.post(url, json=proposal, headers=auth(AUDIO)).json()['status'] == 'preparing'
                assert api.delete(f'{url}/{key}', headers=auth(AUDIO)).status_code == 409
            finally:
                release.set()
            assert pending.result(timeout=10).json()['status'] == 'ready'
        assert api.delete(f'{url}/{key}', headers=auth(AUDIO)).json() == {'released': True}
    finally:
        release.set(); api.close(); engine.dispose()

def test_agent_catalog_uses_separate_scope_and_actual_mcp(tmp_path, monkeypatch):
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN', TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_ORPHAN_RESULTS_AUDIO_TOKEN', AUDIO)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN', 'J' * 43)
    api = client()
    job, lease = make_job(queue, spec, 'agent-orphan')
    path = write_wav(tmp_path, job.id)
    partial = path.with_name(f'.{job.id}.{lease.token}.partial')
    path.rename(partial)
    queue.fail(job.id, lease.token, 'worker_error')
    try:
        track_id = make_track(tmp_path, queue, spec, 'finished-work-link')
        final = tmp_path / 'music-artifacts' / f'{track_id}.wav'; final.chmod(0o600)
        work_link = final.with_name(f'.{track_id}.{uuid4()}.partial'); os.link(final, work_link)
        endpoint = '/api/v1/orphan-results'
        assert api.get(endpoint).status_code == 401
        assert api.get(endpoint, headers=auth('J' * 43)).status_code == 403
        page = api.get(endpoint, headers=auth(TOKEN))
        assert page.status_code == 200 and page.headers['cache-control'] == 'private, no-store'
        assert page.json()['items'][0]['job_id'] == job.id and page.json()['items'][0]['file_state'] == 'no_final'
        result = api.get(f'{endpoint}/{job.id}/partials', headers=auth(TOKEN))
        assert result.status_code == 200 and result.json()['items'][0]['file_state'] == 'candidate'
        assert lease.token not in result.text and str(tmp_path) not in result.text
        assert api.get(endpoint, headers={**auth(TOKEN), 'Origin': 'https://example.test'}).status_code == 403
        assert api.get(endpoint + '/invalid/partials', headers=auth(TOKEN)).status_code == 404
        count_url = '/api/v1/orphan-completed-links'
        assert api.get(count_url, headers=auth('J' * 43)).status_code == 403
        count = api.get(count_url, headers=auth(TOKEN))
        assert count.status_code == 200 and count.json() == {'count': 1, 'truncated': False}
        candidates_url = '/api/v1/orphan-completed-link-candidates'
        assert api.get(candidates_url, headers=auth('J' * 43)).status_code == 403
        candidates = api.get(candidates_url, headers=auth(TOKEN))
        assert candidates.status_code == 200 and candidates.headers['cache-control'] == 'private, no-store'
        item = candidates.json()['items'][0]
        assert item['job_id'] == track_id and item['size_bytes'] == final.stat().st_size
        assert work_link.name not in candidates.text and str(tmp_path) not in candidates.text
        stat = final.stat(); os.utime(final, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        newer = api.get(candidates_url, headers=auth(TOKEN))
        assert newer.json()['items'][0]['id'] == item['id'] and newer.json()['items'][0]['revision'] != item['revision']
        with quiet_music(tmp_path):
            assert api.get(count_url, headers=auth(TOKEN)).status_code == 409
            assert api.get(candidates_url, headers=auth(TOKEN)).status_code == 409

        backend = Path(__file__).resolve().parents[1]
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
        env = os.environ.copy(); env.update(PYTHONPATH=str(backend), NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN=TOKEN)
        restart_key=str(uuid4())
        process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'newsrs.agent_audio_api:app', '--host', '127.0.0.1', '--port', str(port), '--no-proxy-headers'], cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(150):
                if process.poll() is not None: raise AssertionError('Agent stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}{endpoint}', headers=auth(TOKEN)), timeout=1): pass
                    break
                except URLError: time.sleep(.05)
            else: raise AssertionError('Agent unavailable')
            params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], cwd=backend, env={'PYTHONPATH': str(backend), 'NEWSRS_AGENT_AUDIO_PORT': str(port), 'NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN': TOKEN, 'NEWSRS_AGENT_ORPHAN_RESULTS_AUDIO_TOKEN': AUDIO, 'NEWSRS_MCP_ALLOWED_SCOPES': 'ORPHAN_RESULTS_READ,ORPHAN_RESULTS_AUDIO'})
            async def exercise():
                async with Client(params) as mcp:
                    tools = {tool.name for tool in (await mcp.list_tools()).tools}
                    assert tools == {'get_work_link_cleanup_policy', 'get_work_link_cleanup', 'list_unregistered_music_results', 'list_unregistered_music_partials', 'count_completed_music_work_links', 'list_completed_music_work_links', 'create_orphan_music_snapshot', 'get_orphan_music_snapshot', 'read_orphan_music_chunk', 'release_orphan_music_snapshot'}
                    listed = await mcp.call_tool('list_unregistered_music_results', {})
                    assert not listed.is_error and listed.structured_content == page.json()
                    parts = await mcp.call_tool('list_unregistered_music_partials', {'job_id': job.id})
                    assert not parts.is_error and parts.structured_content == result.json()
                    counted = await mcp.call_tool('count_completed_music_work_links', {})
                    assert not counted.is_error and counted.structured_content == count.json()
                    links = await mcp.call_tool('list_completed_music_work_links', {})
                    assert not links.is_error and links.structured_content == newer.json()
                    original=partial.read_bytes(); snapshot_id=str(uuid4())
                    proposal={'snapshot_id':snapshot_id,'job_id':job.id,'partial_id':result.json()['items'][0]['id']}
                    created=await mcp.call_tool('create_orphan_music_snapshot',{'data':proposal})
                    assert not created.is_error and created.structured_content['sha256']==sha256(original).hexdigest()
                    looked=await mcp.call_tool('get_orphan_music_snapshot',{'snapshot_id':snapshot_id})
                    assert looked.structured_content == created.structured_content
                    repeat=await mcp.call_tool('create_orphan_music_snapshot',{'data':proposal});assert repeat.structured_content == created.structured_content
                    wrong=await mcp.call_tool('create_orphan_music_snapshot',{'data':{**proposal,'partial_id':None}});assert wrong.is_error
                    with partial.open('r+b') as f:f.seek(-1,2);f.write(b'\x01')
                    copied=bytearray();offset=0
                    while offset is not None:
                        chunk=await mcp.call_tool('read_orphan_music_chunk',{'snapshot_id':snapshot_id,'expected_sha256':created.structured_content['sha256'],'offset':offset,'length':32768})
                        assert not chunk.is_error,chunk
                        copied.extend(base64.b64decode(chunk.structured_content['base64']));offset=chunk.structured_content['next_offset']
                    assert bytes(copied)==original
                    assert (await mcp.call_tool('read_orphan_music_chunk',{'snapshot_id':snapshot_id,'expected_sha256':'0'*64})).is_error
                    released=await mcp.call_tool('release_orphan_music_snapshot',{'snapshot_id':snapshot_id});assert not released.is_error and released.structured_content=={'released':True}
                    assert (await mcp.call_tool('get_orphan_music_snapshot',{'snapshot_id':snapshot_id})).is_error
                    before_restart=await mcp.call_tool('create_orphan_music_snapshot',{'data':{**proposal,'snapshot_id':restart_key}})
                    assert not before_restart.is_error and before_restart.structured_content['status']=='ready'
            asyncio.run(exercise())
        finally:
            process.terminate(); process.wait(timeout=10)
        process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'newsrs.agent_audio_api:app', '--host', '127.0.0.1', '--port', str(port), '--no-proxy-headers'], cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(150):
                if process.poll() is not None: raise AssertionError('Restarted agent stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}{endpoint}', headers=auth(TOKEN)), timeout=1): pass
                    break
                except URLError: time.sleep(.05)
            else: raise AssertionError('Restarted agent unavailable')
            with pytest.raises(HTTPError) as error:
                urlopen(Request(f'http://127.0.0.1:{port}/api/v1/orphan-snapshots/{restart_key}',headers=auth(AUDIO)),timeout=2)
            assert error.value.code == 404
        finally:
            process.terminate(); process.wait(timeout=10)
        assert partial.exists() and work_link.exists() and final.exists() and queue.get(job.id).status == 'failed'
    finally:
        api.close(); engine.dispose()
