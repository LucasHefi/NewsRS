#!/usr/bin/env python3
"""Opt-in synthetic RSS -> local LLM -> YuE worker -> approved playlist probe.

Uses a disposable database and a private CPU-only Ollama in bubblewrap. The
installed YuE runtime uses the GPU. An explicit option also runs OBS in a
disposable, isolated profile and streams only to its own local receiver.
No physical audio device or external streaming service is used.
The Ollama sandbox shares the host network solely so the API can reach its
loopback endpoint; its model and installation are mounted read-only.
"""
import argparse
from array import array
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4
import wave

from fastapi.testclient import TestClient
import httpx

from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.music_watch_status import observe
from newsrs.rss_fetch import FeedResponse
from newsrs.ffmpeg_audio import hls_encode_command


def check(response, status=200):
    if response.status_code != status:
        raise RuntimeError(f'Unexpected API response {response.status_code}: {response.text[:300]}')
    return response.json()


def stop(process):
    if process is None:
        return
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def test_isolated_obs(root: Path, artifact: Path, job_id: str, entry_id: str, digest: str):
    """Copy only this probe's data into an independently checked OBS sandbox."""
    if not root.name.startswith('newsrs-rss-music-'):
        # The OBS guard accepts only a freshly created private temporary root.
        # Other probe layouts first make a consistent copy into such a root.
        with tempfile.TemporaryDirectory(prefix='newsrs-rss-music-') as temporary:
            copied = Path(temporary)
            with sqlite3.connect(root / 'newsrs.sqlite3') as source, sqlite3.connect(copied / 'newsrs.sqlite3') as target:
                source.backup(target)
            copied_audio = copied / 'audio.wav'
            shutil.copyfile(artifact, copied_audio)
            return test_isolated_obs(copied, copied_audio, job_id, entry_id, digest)
    probe = Path(__file__).resolve().with_name('obs_runtime_isolation.py')
    negative = subprocess.run([sys.executable, str(probe), '--negative-control'], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True, timeout=30)
    if not json.loads(negative.stdout.splitlines()[-1]).get('negative_control_pass'):
        raise RuntimeError('OBS isolation negative control failed.')
    snapshot = root / 'obs-snapshot'
    snapshot.mkdir(mode=0o700)
    with sqlite3.connect(root / 'newsrs.sqlite3') as source, sqlite3.connect(snapshot / 'newsrs.sqlite3') as target:
        source.backup(target)
    shutil.copyfile(artifact, snapshot / 'audio.wav')
    (snapshot / 'meta.json').write_text(json.dumps({'job_id': job_id, 'entry_id': entry_id,
                                                   'audio_sha256': digest}), encoding='utf-8')
    for file in snapshot.iterdir():
        file.chmod(0o600)
    completed = subprocess.run([sys.executable, str(probe), '--obs-av-pipeline', str(snapshot)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, timeout=180)
    if completed.returncode != 0:
        try:
            smoke = json.loads(completed.stdout.splitlines()[-1]).get('obs_smoke', {})
            failure = smoke.get('integration_error') or smoke.get('integration') or []
        except (ValueError, IndexError):
            failure = []
        raise RuntimeError('Isolated OBS probe failed: ' + str(failure)[:400] +
                           '; exit=' + str(completed.returncode) + '; stderr=' + completed.stderr[-1200:])
    result = json.loads(completed.stdout.splitlines()[-1])
    integration = result.get('obs_smoke', {}).get('integration', {})
    stream = integration.get('product_stream', {})
    capture = stream.get('av_capture', {})
    comparison = capture.get('pipeline_audio_similarity', {})
    if (not result.get('pass') or not result.get('pipeline_files_expected') or result.get('pipeline_writable') is not False
            or integration.get('ok') is not True or comparison.get('matched') is not True
            or capture.get('video_ok') is not True or stream.get('stream_inactive_after') is not True
            or integration.get('managed_stopped') is not True or result['obs_smoke'].get('obs_exit_code') != 0):
        raise RuntimeError('Isolated OBS pipeline did not confirm matching audio and picture.')
    return {'negative_control_pass': True, 'isolation_pass': True, 'snapshot_read_only': True,
            'source_audio_sha256': digest, 'obs_version': result['obs_smoke']['obs_version'],
            'local_rtmp_stream_start': stream['start'], 'local_rtmp_stream_stop': stream['stop'],
            'received_frames': stream['received_frames'], 'received_audio': comparison,
            'received_red_pixels': capture['red_pixels'], 'obs_exited': result['obs_smoke'].get('obs_exit_code'),
            'managed_bridge_stopped': integration.get('managed_stopped')}


def test_hls(client, audio, article_id, ffmpeg_path=None, ffmpeg_source='system'):
    """Exercise the actual local HLS bridge and reject a revoked source."""
    ffmpeg = None
    if ffmpeg_source == 'system':
        ffmpeg = ffmpeg_path or shutil.which('ffmpeg')
        if not ffmpeg:
            raise RuntimeError('FFmpeg was not found.')
        ffmpeg = str(Path(ffmpeg).resolve(strict=True))
    started = check(client.post('/api/v1/obs/hls-bridge/start', json={
        'allow_local_clients': True, 'ffmpeg_path': ffmpeg, 'ffmpeg_source':ffmpeg_source}))
    if started['status'] != 'running':
        raise RuntimeError('HLS bridge did not start.')
    base = f"http://127.0.0.1:{started['port']}"
    try:
        if ffmpeg_source == 'flatpak_runtime':
            from newsrs.obs_hls_runtime import manager
            if manager._ffmpeg_temp is None:
                raise RuntimeError('Temporary runtime launcher unavailable.')
            ffmpeg = str(Path(manager._ffmpeg_temp.name) / 'ffmpeg')
        with httpx.Client(trust_env=False, timeout=120) as http:
            manifest = http.get(base + '/hls/index.m3u8')
            if manifest.status_code != 200:
                raise RuntimeError('HLS manifest unavailable.')
            segments = [line for line in manifest.text.splitlines() if line.startswith('/hls/')]
            if len(segments) != 1:
                raise RuntimeError('Unexpected HLS playlist.')
            segment = http.get(base + segments[0])
            if segment.status_code != 200:
                raise RuntimeError('Generated track HLS segment unavailable.')
            reference = subprocess.run(hls_encode_command(ffmpeg, 0), input=audio,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120, check=True)
            if reference.stdout != segment.content:
                raise RuntimeError('HLS segment did not match an independent encoding of the generated WAV.')
            decoded = subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-protocol_whitelist', 'pipe',
                '-f', 'mpegts', '-i', 'pipe:0', '-map', '0:a:0', '-ac', '2', '-ar', '48000',
                '-f', 's16le', 'pipe:1'], input=segment.content, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=30, check=True).stdout
            pcm = array('h'); pcm.frombytes(decoded)
            if len(decoded) % 4 or len(pcm) < 96000 or not any(pcm):
                raise RuntimeError('Decoded HLS segment did not contain stereo audio.')
            check(client.post(f'/api/v1/articles/{article_id}/decision', json={'decision': 'rejected'}))
            manifest_after = http.get(base + '/hls/index.m3u8').status_code
            segment_after = http.get(base + segments[0]).status_code
            if manifest_after != 409 or segment_after != 409:
                raise RuntimeError('HLS bridge did not reject the invalidated source.')
            return {'segment_matches_independent_encoding': True,
                    'segment_sha256': hashlib.sha256(segment.content).hexdigest(),
                    'segment_bytes': len(segment.content), 'decoded_stereo_frames': len(decoded) // 4,
                    'decoded_nonzero': True, 'revoked_manifest_status': manifest_after,
                    'revoked_segment_status': segment_after}
    finally:
        stopped = check(client.post('/api/v1/obs/hls-bridge/stop'))
        if stopped['status'] != 'stopped':
            raise RuntimeError('HLS bridge did not stop.')


def main():
    if not __debug__:
        raise RuntimeError('This probe requires Python assertions; do not run with -O.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-gpu', action='store_true')
    parser.add_argument('--test-hls', action='store_true', help='Also run the local HLS bridge on generated audio.')
    parser.add_argument('--ffmpeg', type=Path, help='Absolute FFmpeg executable path for the optional HLS check.')
    parser.add_argument('--hls-flatpak-runtime', action='store_true', help='Use the installed Flatpak runtime FFmpeg for HLS.')
    parser.add_argument('--test-isolated-obs', action='store_true',
                        help='Also run OBS in a disposable isolated profile with a local-only receiver.')
    parser.add_argument('--ollama-install', type=Path, required=True)
    parser.add_argument('--ollama-models', type=Path, required=True)
    parser.add_argument('--text-model', required=True)
    args = parser.parse_args()
    if not args.run_synthetic_gpu:
        parser.error('The test starts a local text model and a GPU worker; supply --run-synthetic-gpu.')
    if args.hls_flatpak_runtime and (not args.test_hls or args.ffmpeg):
        parser.error('Flatpak runtime requires --test-hls and cannot be combined with --ffmpeg.')
    install = args.ollama_install.resolve(strict=True)
    models = args.ollama_models.resolve(strict=True)
    if not (install / 'bin/ollama').is_file() or not models.is_dir():
        parser.error('Ollama installation or models directory not found.')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    with tempfile.TemporaryDirectory(prefix='newsrs-rss-music-') as temp:
        root = Path(temp)
        log = root / 'ollama.log'
        cmd = ['bwrap', '--die-with-parent', '--unshare-all', '--share-net', '--new-session',
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
               '--symlink', 'usr/bin', '/bin', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp',
               '--dir', '/opt', '--ro-bind', str(install), '/opt/ollama', '--ro-bind', str(models), '/models',
               '--clearenv', '--setenv', 'HOME', '/tmp', '--setenv', 'PATH', '/usr/bin:/bin',
               '--setenv', 'OLLAMA_HOST', f'127.0.0.1:{port}', '--setenv', 'OLLAMA_MODELS', '/models',
               '--setenv', 'OLLAMA_NO_CLOUD', '1', '--setenv', 'CUDA_VISIBLE_DEVICES', '-1',
               '/opt/ollama/bin/ollama', 'serve']
        started = time.monotonic()
        ollama = watcher = None
        with log.open('wb') as log_file:
            try:
                ollama = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT)
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    if ollama.poll() is not None:
                        raise RuntimeError('Isolated local text service stopped during startup.')
                    try:
                        with httpx.Client(trust_env=False, timeout=1) as http:
                            response = http.get(base + '/api/tags')
                        if response.status_code == 200:
                            available = [item['name'] for item in response.json()['models']]
                            if args.text_model not in available:
                                raise RuntimeError('Requested text model is absent in the read-only model store.')
                            break
                    except httpx.HTTPError:
                        time.sleep(.1)
                else:
                    raise RuntimeError('Isolated local text service did not start.')
                with patch.dict(os.environ, {'NEWSRS_DATA_DIR': str(root), 'NEWSRS_MUSIC_WORKER_MODE': 'external'}):
                    upgrade_database(root / 'newsrs.sqlite3')
                    with TestClient(app, client=('127.0.0.1', 12345)) as client:
                        feed = check(client.post('/api/v1/feeds', json={'title': 'Fiktivní zkušební zdroj', 'url': 'https://example.org/rss'}), 201)
                        xml = ('<rss><channel><item><guid>test-pipeline-1</guid>'
                               '<title>Ve městě otevřeli novou knihovnu</title>'
                               '<description>Fiktivní zpráva: město dnes otevřelo veřejnou knihovnu.</description>'
                               '</item></channel></rss>').encode()
                        with patch('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, xml, None, None, url)):
                            check(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
                        article = check(client.get('/api/v1/articles'))[0]
                        check(client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'}))
                        prompt = check(client.post('/api/v1/prompts', json={'name': 'Fiktivní píseň',
                            'instruction': 'Napiš pouze krátkou českou sloku o zprávě, nejvýše dva řádky. Nepřidávej jiná fakta.'}), 201)
                        generated = check(client.post('/api/v1/lyric-generations', json={
                            'request_key': str(uuid4()), 'article_id': article['id'], 'article_revision_id': article['current_revision_id'],
                            'prompt_id': prompt['id'], 'prompt_revision_id': prompt['current']['id'], 'title': 'Knihovna',
                            'endpoint': base, 'model': args.text_model, 'style': 'krátká sloka', 'output_limit': 150, 'timeout_seconds': 120}))
                        if generated['status'] != 'completed':
                            raise RuntimeError('Local text generation did not complete: ' + str(generated.get('failure_code')))
                        # Release the private text model before the GPU job starts.
                        stop(ollama)
                        ollama = None
                        lyric = next(x for x in check(client.get('/api/v1/lyrics')) if x['id'] == generated['document_id'])
                        assert lyric['source']['article_revision_id'] == article['current_revision_id']
                        assert lyric['generation']['prompt_revision_id'] == prompt['current']['id']
                        assert lyric['current']['status'] == 'draft'
                        text_body = lyric['current']['body']
                        lyric = check(client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id': lyric['current']['id']}))
                        # The acknowledgment exists only in the disposable test database; it is not the user's decision.
                        check(client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}))
                        catalog = check(client.get('/api/v1/models'))
                        check(client.post('/api/v1/models/select', json={'source': 'local_studio', 'expected_revision': catalog['preference_revision']}))
                        env = os.environ.copy()
                        env['PYTHONPATH'] = str(Path(__file__).resolve().parents[2] / 'backend')
                        watcher = subprocess.Popen([sys.executable, '-m', 'newsrs.music_watch', '--run', '--poll-seconds', '1'],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
                        for _ in range(100):
                            if watcher.poll() is not None:
                                raise RuntimeError('Music watcher stopped during startup.')
                            if observe(root)['state'] == 'recent':
                                break
                            time.sleep(.05)
                        else:
                            raise RuntimeError('Music watcher did not start.')
                        job = check(client.post('/api/v1/music/jobs', json={'request_key': str(uuid4()),
                            'lyric_document_id': lyric['id'], 'lyric_revision_id': lyric['current']['id'],
                            'style': 'Czech language, melodic pop', 'duration_seconds': 10, 'steps': 8, 'seed': 42}))
                        assert job['created'] and job['worker_mode'] == 'external' and not job['worker_started']
                        deadline = time.monotonic() + 180
                        while time.monotonic() < deadline:
                            if watcher.poll() is not None:
                                raise RuntimeError('Music watcher stopped during generation.')
                            status = next(x for x in check(client.get('/api/v1/music/jobs')) if x['id'] == job['job_id'])
                            if status['status'] == 'succeeded':
                                break
                            if status['status'] in ('failed', 'cancelled', 'interrupted'):
                                raise RuntimeError('Music generation failed: ' + str(status))
                            time.sleep(.5)
                        else:
                            raise RuntimeError('Music generation timed out.')
                        track = next(x for x in check(client.get('/api/v1/tracks')) if x['id'] == job['job_id'])
                        assert status['lyric_revision_id'] == lyric['current']['id']
                        assert track['status'] == 'draft' and track['file_present'] and track['source_current']
                        check(client.post(f"/api/v1/tracks/{job['job_id']}/decisions", json={'decision': 'approved', 'expected_sequence': 0}), 201)
                        playlist = check(client.post('/api/v1/playlist/entries', json={'artifact_id': job['job_id'], 'expected_revision': 0}), 201)
                        entry = playlist['entries'][0]
                        assert entry['artifact_id'] == job['job_id'] and entry['article_title'] == article['title']
                        assert entry['approved'] and entry['source_current'] and entry['lyric_current']
                        audio = client.get(f"/api/v1/playlist/entries/{entry['id']}/audio")
                        if audio.status_code != 200:
                            raise RuntimeError('Playlist audio unavailable.')
                        artifact = root / 'music-artifacts' / (job['job_id'] + '.wav')
                        digest = hashlib.sha256(audio.content).hexdigest()
                        assert digest == hashlib.sha256(artifact.read_bytes()).hexdigest()
                        with wave.open(str(artifact), 'rb') as wav:
                            audio_info = {'frames': wav.getnframes(), 'channels': wav.getnchannels(),
                                          'sample_rate': wav.getframerate(), 'sample_width': wav.getsampwidth()}
                            assert wav.getsampwidth() == 2 and wav.getnchannels() == 2
                            samples = array('h', wav.readframes(wav.getnframes()))
                            if sys.byteorder != 'little':
                                samples.byteswap()
                            audio_info['peak_pcm16'] = max(abs(value) for value in samples)
                            audio_info['full_scale_samples'] = sum(abs(value) >= 32767 for value in samples)
                            audio_info['total_samples'] = len(samples)
                            assert audio_info['peak_pcm16'] > 0
                        obs_result = None
                        if args.test_isolated_obs:
                            stop(watcher)
                            watcher = None
                            obs_result = test_isolated_obs(root, artifact, job['job_id'], entry['id'], digest)
                        hls_result = test_hls(client, audio.content, article['id'], args.ffmpeg,
                                              'flatpak_runtime' if args.hls_flatpak_runtime else 'system') if args.test_hls else None
                        if not args.test_hls:
                            check(client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'rejected'}))
                        revoked = check(client.get('/api/v1/playlist'))['entries'][0]
                        assert not revoked['source_current']
                        assert client.get(f"/api/v1/playlist/entries/{entry['id']}/audio").status_code == 409
                        report = {'ok': True, 'rss_fetch': 'synthetic_fixture', 'text_model': args.text_model,
                                  'text_service': 'isolated_cpu_ollama_read_only_models', 'lyric': text_body,
                                  'source_and_prompt_match': True, 'generated_draft_then_approved': True,
                                  'music_worker': 'external_yue2_gpu', 'music_job_succeeded': True,
                                  'track_draft_then_approved': True, 'playlist_audio_matches_artifact': True,
                                  'source_rejection_blocks_new_audio_request': True, 'audio_sha256': digest,
                                  'hls': hls_result, 'isolated_obs': obs_result,
                                  'audio_bytes': len(audio.content), **audio_info, 'elapsed_seconds': round(time.monotonic()-started, 2)}
                print(json.dumps(report, ensure_ascii=False))
            finally:
                stop(watcher)
                stop(ollama)
    return 0


if __name__ == '__main__':
    sys.exit(main())
