#!/usr/bin/env python3
"""Run the Windows supervisor only with disposable synthetic data."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
        or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
    raise SystemExit('Use only a disposable GitHub-hosted Windows runner.')
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from newsrs.windows_files import create_private_directory, hold_directory
from newsrs.migrate import upgrade_database
from synthetic_restore_fixture import populate


def main():
    from fastapi import HTTPException
    from fastapi.testclient import TestClient
    from newsrs.main import app
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    ffmpeg = runner / 'newsrs-pipe-ffmpeg.exe'
    if hashlib.sha256(ffmpeg.read_bytes()).hexdigest() != '2ce797a0f88d7f067180338fb227f7b1928ea727bd9a4d7a1d022f7c52af71a3':
        raise RuntimeError('Unexpected test encoder')
    with tempfile.TemporaryDirectory(prefix='newsrs-supervisor-', dir=runner) as directory:
        parent = Path(directory)
        data = parent / 'data'
        with hold_directory(parent): create_private_directory(data)
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        upgrade_database(data / 'newsrs.sqlite3')
        fixture = populate(data)
        with TestClient(app) as client:
            if client.post(f"/api/v1/tracks/{fixture['audio_id']}/decisions",
                           json={'decision':'approved', 'expected_sequence':0}).status_code != 201:
                raise RuntimeError('Approval failed')
            if client.post('/api/v1/playlist/entries', json={'artifact_id':fixture['audio_id'], 'expected_revision':0}).status_code != 201:
                raise RuntimeError('Playlist failed')
        from newsrs.obs_hls_runtime import HlsManager
        manager = HlsManager()
        second = HlsManager()
        connection = None
        try:
            response = manager._start_windows(str(ffmpeg))
            if response.get('status') != 'running' or type(response.get('port')) is not int:
                raise RuntimeError('Supervisor was not ready')
            try:
                second._start_windows(str(ffmpeg))
            except HTTPException as error:
                if error.status_code != 409: raise
            else:
                raise RuntimeError('Second supervisor was not rejected')
            connection = http.client.HTTPConnection('127.0.0.1', response['port'], timeout=20)
            connection.request('GET', '/live/audio.ts')
            stream = connection.getresponse()
            if stream.status != 200: raise RuntimeError('Live stream was not available')
            chunks = bytearray(); deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                block = stream.read1(16384)
                if not block: raise RuntimeError('Live stream stopped early')
                chunks.extend(block)
            snapshot = manager.control('snapshot')
            if snapshot.get('state') != 'playing': raise RuntimeError('Playback control was not available')
            if manager.control('effect') != {'state':'disabled', 'latency_frames':None, 'clipped_samples':0}:
                raise RuntimeError('Disabled effect status was not available')
            if manager.control('effect-control') != {'state':'inactive'}:
                raise RuntimeError('Inactive effect control status was not available')
            if manager.control('effect-bypass', session_id='a'*32, bypassed=True) != {'state':'unavailable'}:
                raise RuntimeError('Unsupported effect bypass was available')
            playback_id = snapshot['playback_id']
            if manager.control('skip', playback_id) != {'state':'accepted'}:
                raise RuntimeError('Skip was not accepted')
            if manager.control('skip', playback_id) != {'state':'changed'}:
                raise RuntimeError('Stale skip was not rejected')
            connection.close(); connection = None
            decoded = subprocess.run([str(ffmpeg), '-v', 'error', '-f', 'mpegts', '-i', 'pipe:0',
                '-f', 's16le', '-ac', '2', '-ar', '48000', 'pipe:1'], input=chunks,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True).stdout
            if len(decoded) < 48000 * 4 or not any(decoded): raise RuntimeError('No decoded audio')
            if manager.stop() != {'status':'stopped', 'port':None}: raise RuntimeError('Supervisor failed to stop')
            if second._start_windows(str(ffmpeg)).get('status') != 'running':
                raise RuntimeError('Lock was not released after stopping')
            if second.stop() != {'status':'stopped', 'port':None}: raise RuntimeError('Second supervisor failed to stop')
            os.link(data / '.hls-bridge.lock', data / 'extra-lock-link')
            try:
                try: manager._start_windows(str(ffmpeg))
                except HTTPException as error:
                    if error.status_code != 503: raise
                else: raise RuntimeError('Multi-link lock file was accepted')
            finally:
                (data / 'extra-lock-link').unlink()
            if manager._start_windows(str(ffmpeg)).get('status') != 'running':
                raise RuntimeError('Supervisor did not start after lock-file check')
            killed = manager._process
            killed.kill(); killed.wait(timeout=10)
            if second._start_windows(str(ffmpeg)).get('status') != 'running':
                raise RuntimeError('Lock was not released after owner termination')
            if second.stop() != {'status':'stopped', 'port':None}: raise RuntimeError('Restarted supervisor failed to stop')
            print(json.dumps({'supervisor_started':True, 'synthetic_audio_decoded':True, 'supervisor_stopped':True,
                              'skip_accepted_and_stale_rejected':True, 'disabled_effect_status_read':True,
                              'inactive_effect_control_read':True, 'effect_bypass_unavailable':True,
                              'second_start_rejected':True, 'lock_released_after_stop':True,
                              'multi_link_rejected':True, 'lock_released_after_crash':True}), flush=True)
        finally:
            if connection is not None: connection.close()
            manager.close()
            second.close()


if __name__ == '__main__': main()
