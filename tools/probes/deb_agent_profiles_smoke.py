#!/usr/bin/env python3
"""Exercise packaged DEB agent API and MCP against disposable local data."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from mcp import Client
from mcp.client.stdio import StdioServerParameters


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--run-synthetic-local', action='store_true')
    args = parser.parse_args()
    if not args.run_synthetic_local:
        parser.error('Pass --run-synthetic-local to run with disposable data.')
    package = args.package.resolve(strict=True)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    if not re.fullmatch(r'[a-f0-9]{64}', args.expected_sha256) or digest != args.expected_sha256:
        parser.error('Package hash does not match.')
    with tempfile.TemporaryDirectory(prefix='newsrs-packaged-agent-') as directory:
        root = Path(directory); extracted = root / 'package'; extracted.mkdir()
        data = root / 'data'; data.mkdir(mode=0o700)
        subprocess.run(['dpkg-deb', '--extract', str(package), str(extracted)], check=True)
        library = extracted / 'usr/lib/newsrs-prototype/python'
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
        read_token, write_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        env = {'HOME': str(root), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
               'PYTHONPATH': str(library), 'PYTHONNOUSERSITE': '1', 'NEWSRS_DATA_DIR': str(data),
               'NEWSRS_AGENT_STREAM_SETTINGS_TOKEN': read_token,
               'NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN': write_token, 'NEWSRS_AGENT_AUDIO_PORT': str(port)}
        python = '/usr/bin/python3.14'
        subprocess.run([python, '-s', '-m', 'newsrs.migrate'], env=env, check=True, capture_output=True, timeout=30)
        service = subprocess.Popen([python, '-s', '-m', 'newsrs.agent_audio_api', '--port', str(port)],
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            opener = build_opener(ProxyHandler({}))
            for _ in range(100):
                if service.poll() is not None:
                    raise RuntimeError('Packaged agent service stopped.')
                try:
                    request = Request(f'http://127.0.0.1:{port}/api/v1/stream-profiles',
                                      headers={'Authorization': 'Bearer ' + read_token})
                    with opener.open(request, timeout=1) as response:
                        assert json.loads(response.read()) == []
                    break
                except URLError:
                    time.sleep(0.05)
            else:
                raise RuntimeError('Packaged agent service did not become ready.')

            async def exercise():
                params = StdioServerParameters(command=python, args=['-s', '-m', 'newsrs.mcp_audio_server'], env=env, cwd=str(root))
                async with Client(params) as client:
                    result = await client.call_tool('create_stream_profile', {'draft': {'name': 'Zkušební profil', 'platform': 'custom'}})
                    assert not result.is_error
                    profile = result.structured_content
                    validation = await client.call_tool('validate_stream_profile', {'profile_id': profile['id']})
                    assert not validation.is_error and validation.structured_content['validation']['applied'] is False
                    draft = {**profile['draft'], 'video_kbps': 7200, 'expected_revision': 1}
                    updated = await client.call_tool('update_stream_profile', {'profile_id': profile['id'], 'draft': draft})
                    assert not updated.is_error and updated.structured_content['revision'] == 2
                    assert (await client.call_tool('update_stream_profile', {'profile_id': profile['id'], 'draft': draft})).is_error
                    assert (await client.call_tool('get_stream_profile', {'profile_id': profile['id']})).structured_content['draft']['video_kbps'] == 7200
            asyncio.run(exercise())
        finally:
            service.terminate()
            stdout, stderr = service.communicate(timeout=10)
            if read_token in stdout + stderr or write_token in stdout + stderr:
                raise RuntimeError('Token appeared in service output.')
    print(json.dumps({'package_sha256': digest, 'disposable_data': True, 'packaged_agent_and_mcp': True,
                      'profile_create_validate_update_and_conflict': True, 'obs_started': False, 'system_installation': False}))


if __name__ == '__main__':
    main()
