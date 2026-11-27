#!/usr/bin/env python3
"""Run a local Flatpak bundle in a disposable per-user installation, without OBS."""
import argparse
import atexit
import base64
import fcntl
from configparser import ConfigParser
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


APP_ID = 'io.github.LucasHefi.NewsRS'
ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--expected-ui-sha256')
    parser.add_argument('--expected-ui-css-sha256')
    parser.add_argument('--expected-tracks-sha256')
    parser.add_argument('--expected-music-api-sha256')
    parser.add_argument('--expected-workflow-sha256')
    parser.add_argument('--expected-orphan-recovery-sha256')
    parser.add_argument('--expected-lyrics-sha256')
    parser.add_argument('--expected-lyric-generation-sha256')
    parser.add_argument('--check-lyric-source-filter', action='store_true')
    parser.add_argument('--expected-agent-sha256')
    parser.add_argument('--expected-agent-obs-sha256')
    parser.add_argument('--expected-obs-stream-control-sha256')
    parser.add_argument('--expected-hls-sha256')
    parser.add_argument('--expected-live-sha256')
    parser.add_argument('--expected-playback-bridge-sha256')
    parser.add_argument('--expected-supervisor-sha256')
    parser.add_argument('--expected-playback-lease-sha256')
    parser.add_argument('--expected-hls-runtime-sha256')
    parser.add_argument('--expected-obs-scene-sha256')
    parser.add_argument('--expected-obs-scene-control-sha256')
    parser.add_argument('--expected-mcp-sha256')
    parser.add_argument('--check-visual-bridge', action='store_true')
    parser.add_argument('--check-visual-asset-delete', action='store_true')
    parser.add_argument('--expected-visual-media-sha256')
    parser.add_argument('--expected-visual-runtime-sha256')
    parser.add_argument('--expected-visual-supervisor-sha256')
    parser.add_argument('--expected-visual-bridge-sha256')
    parser.add_argument('--expected-visual-js-sha256')
    parser.add_argument('--expected-vst3-api-sha256')
    parser.add_argument('--expected-system-metrics-sha256')
    parser.add_argument('--expected-alerts-sha256')
    parser.add_argument('--expected-backup-api-sha256')
    parser.add_argument('--expected-backup-bundle-sha256')
    parser.add_argument('--expected-backup-cleanup-sha256')
    parser.add_argument('--expected-vst3-schema-sha256')
    parser.add_argument('--expected-vst3-publication-sha256')
    parser.add_argument('--expected-vst3-publication-schema-sha256')
    parser.add_argument('--expected-model-sources-sha256')
    parser.add_argument('--expected-acestep-sources-sha256')
    parser.add_argument('--expected-model-lifecycle-sha256')
    parser.add_argument('--check-model-removal', action='store_true')
    parser.add_argument('--expected-playlist-sha256')
    parser.add_argument('--expect-vst3-unavailable', action='store_true')
    parser.add_argument('--music-queue-browser', action='store_true')
    parser.add_argument('--track-search-browser', action='store_true')
    parser.add_argument('--playlist-search-browser', action='store_true')
    parser.add_argument('--overview-player-browser', action='store_true')
    parser.add_argument('--partial-recovery-browser', action='store_true')
    parser.add_argument('--partial-recovery-final', action='store_true')
    parser.add_argument('--obs-canvas-browser', action='store_true')
    parser.add_argument('--alerts-freshness-browser', action='store_true')
    parser.add_argument('--backup-verification-browser', action='store_true')
    parser.add_argument('--playback-start-timeout-browser', action='store_true')
    parser.add_argument('--expect-ace-unavailable', action='store_true')
    parser.add_argument('--expect-linux-audio-bridge', action='store_true')
    parser.add_argument('--chromium', type=Path)
    parser.add_argument('--run-synthetic-local', action='store_true')
    args = parser.parse_args()
    if not args.run_synthetic_local:
        parser.error('Pass --run-synthetic-local to install in a disposable directory and run locally.')
    if args.playback_start_timeout_browser and not args.overview_player_browser:
        parser.error('Playback timeout test requires the overview player fixture.')
    if (args.music_queue_browser or args.track_search_browser or args.playlist_search_browser or args.overview_player_browser or args.partial_recovery_browser or args.obs_canvas_browser or args.alerts_freshness_browser or args.backup_verification_browser) and (args.chromium is None or not args.chromium.is_absolute() or not args.chromium.is_file()):
        parser.error('Browser test requires an absolute Chromium executable.')
    if args.track_search_browser and (args.music_queue_browser or not args.expected_tracks_sha256 or not args.expected_ui_sha256):
        parser.error('Track search requires its own fixture and expected backend and UI hashes.')
    if args.playlist_search_browser and (args.music_queue_browser or args.track_search_browser or not args.expected_tracks_sha256 or not args.expected_ui_sha256):
        parser.error('Playlist search requires its own fixture and expected backend and UI hashes.')
    if args.overview_player_browser and (args.music_queue_browser or args.track_search_browser or args.playlist_search_browser or not args.expected_tracks_sha256 or not args.expected_ui_sha256 or not args.expected_ui_css_sha256):
        parser.error('Overview player requires its own fixture and expected backend, UI and CSS hashes.')
    if args.partial_recovery_browser and (args.music_queue_browser or args.track_search_browser or args.playlist_search_browser or args.overview_player_browser or not args.expected_orphan_recovery_sha256 or not args.expected_ui_sha256):
        parser.error('Partial recovery requires its own fixture and expected backend and UI hashes.')
    if args.partial_recovery_final and not args.partial_recovery_browser:
        parser.error('Final recovery requires the partial recovery browser fixture.')
    if args.obs_canvas_browser and (args.music_queue_browser or args.track_search_browser or args.playlist_search_browser or args.overview_player_browser or args.partial_recovery_browser or not args.expected_obs_scene_control_sha256 or not args.expected_ui_sha256):
        parser.error('OBS canvas browser requires its own fixture and backend and UI hashes.')
    if args.alerts_freshness_browser and (not args.expected_alerts_sha256 or not args.expected_system_metrics_sha256 or not args.expected_ui_sha256):
        parser.error('Alerts freshness requires backend and UI hashes.')
    if args.backup_verification_browser and (args.music_queue_browser or args.track_search_browser or args.playlist_search_browser or args.overview_player_browser or args.partial_recovery_browser or args.obs_canvas_browser or not args.expected_backup_api_sha256 or not args.expected_backup_bundle_sha256 or not args.expected_backup_cleanup_sha256 or not args.expected_ui_sha256):
        parser.error('Backup verification requires its own fixture and backend and UI hashes.')
    if args.check_lyric_source_filter and (not args.overview_player_browser or not args.expected_lyrics_sha256):
        parser.error('Lyric source filter requires the overview fixture and expected lyric source hash.')
    if args.expect_ace_unavailable and not args.music_queue_browser:
        parser.error('ACE-Step UI check requires --music-queue-browser.')
    if args.check_visual_asset_delete and not args.expected_visual_media_sha256:
        parser.error('Visual deletion requires --expected-visual-media-sha256.')
    bundle = args.bundle.resolve(strict=True)
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    if not re.fullmatch('[a-f0-9]{64}', args.expected_sha256) or digest != args.expected_sha256:
        parser.error('Bundle hash does not match.')

    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-bundle-') as temporary:
        root = Path(temporary)
        home, data, config, cache, runtime, installation, commands = (
            root / name for name in ('home', 'xdg-data', 'config', 'cache', 'runtime', 'installation', 'bin'))
        for path in (home, data, config, cache, runtime, installation, commands):
            path.mkdir(mode=0o700)
        env = {'HOME': str(home), 'XDG_DATA_HOME': str(data), 'XDG_CONFIG_HOME': str(config),
               'XDG_CACHE_HOME': str(cache), 'XDG_RUNTIME_DIR': str(runtime),
               'TMPDIR': str(root),
               'FLATPAK_USER_DIR': str(installation), 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent',
               'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
        subprocess.run(['flatpak', 'install', '--user', '--bundle', '--noninteractive', '--no-related',
                        '--no-deps', '--assumeyes', str(bundle)], env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=90)
        location = subprocess.run(['flatpak', 'info', '--user', '--show-location', APP_ID, 'prototype'],
                                  env=env, capture_output=True, text=True, check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(installation.resolve()):
            raise RuntimeError('App was not installed into the disposable installation')
        for name, expected in (('lyric_generation.py', args.expected_lyric_generation_sha256),
                               ('music_api.py', args.expected_music_api_sha256),
                               ('visual_media.py', args.expected_visual_media_sha256),
                               ('agent_audio_api.py', args.expected_agent_sha256),
                               ('agent_obs_video.py', args.expected_agent_obs_sha256),
                               ('obs_stream_control.py', args.expected_obs_stream_control_sha256),
                               ('sandbox_hls_bridge.py', args.expected_hls_sha256),
                               ('sandbox_live_audio.py', args.expected_live_sha256),
                               ('sandbox_playback_lease.py', args.expected_playback_bridge_sha256),
                               ('hls_supervisor.py', args.expected_supervisor_sha256),
                               ('playback_lease.py', args.expected_playback_lease_sha256),
                               ('obs_visual_runtime.py', args.expected_visual_runtime_sha256),
                               ('visual_supervisor.py', args.expected_visual_supervisor_sha256),
                               ('sandbox_visual_bridge.py', args.expected_visual_bridge_sha256),
                               ('vst3_api.py', args.expected_vst3_api_sha256),
                               ('system_metrics.py', args.expected_system_metrics_sha256),
                               ('alerts.py', args.expected_alerts_sha256),
                               ('backup_api.py', args.expected_backup_api_sha256),
                               ('backup_bundle.py', args.expected_backup_bundle_sha256),
                               ('backup_verify_cleanup.py', args.expected_backup_cleanup_sha256),
                               ('vst3_derivation_schema.py', args.expected_vst3_schema_sha256),
                               ('vst3_publication.py', args.expected_vst3_publication_sha256),
                               ('vst3_publication_schema.py', args.expected_vst3_publication_schema_sha256),
                               ('model_lifecycle.py', args.expected_model_lifecycle_sha256),
                               ('lyrics.py', args.expected_lyrics_sha256),
                               ('playlist.py', args.expected_playlist_sha256),
                               ('obs_hls_runtime.py', args.expected_hls_runtime_sha256),
                               ('obs_scene.py', args.expected_obs_scene_sha256),
                               ('obs_scene_control.py', args.expected_obs_scene_control_sha256),
                               ('mcp_audio_server.py', args.expected_mcp_sha256)):
            if expected:
                source = Path(location) / 'files/lib/newsrs/python/newsrs' / name
                if not re.fullmatch('[a-f0-9]{64}', expected) or hashlib.sha256(source.read_bytes()).hexdigest() != expected:
                    raise RuntimeError('Packaged agent source does not match.')
        if args.expected_model_sources_sha256:
            digest_sources = hashlib.sha256()
            for name in ('model_catalog.py', 'model_downloads.py', 'models_api.py', 'music_api.py', 'music_daemon.py', 'music_runtime.py', 'music_watch.py'):
                digest_sources.update(name.encode('ascii') + b'\0')
                digest_sources.update((Path(location) / 'files/lib/newsrs/python/newsrs' / name).read_bytes())
            if not re.fullmatch('[a-f0-9]{64}', args.expected_model_sources_sha256) or digest_sources.hexdigest() != args.expected_model_sources_sha256:
                raise RuntimeError('Packaged model sources do not match.')
        if args.expected_acestep_sources_sha256:
            digest_sources = hashlib.sha256()
            for name in ('acestep_process.py', 'acestep_worker.py', 'acestep_settings.py', 'acestep_catalog.py', 'music_watch_ace.py', 'music_supervisor.py'):
                digest_sources.update(name.encode('ascii') + b'\0')
                digest_sources.update((Path(location) / 'files/lib/newsrs/python/newsrs' / name).read_bytes())
            if not re.fullmatch('[a-f0-9]{64}', args.expected_acestep_sources_sha256) or digest_sources.hexdigest() != args.expected_acestep_sources_sha256:
                raise RuntimeError('Packaged ACE-Step sources do not match.')
        if args.expected_visual_js_sha256:
            visual = Path(location) / 'files/share/newsrs/visual/visual.js'
            if not re.fullmatch('[a-f0-9]{64}', args.expected_visual_js_sha256) or hashlib.sha256(visual.read_bytes()).hexdigest() != args.expected_visual_js_sha256:
                raise RuntimeError('Packaged visual output does not match.')
        if args.expected_tracks_sha256:
            source = Path(location) / 'files/lib/newsrs/python/newsrs/tracks.py'
            if (not re.fullmatch('[a-f0-9]{64}', args.expected_tracks_sha256) or
                    hashlib.sha256(source.read_bytes()).hexdigest() != args.expected_tracks_sha256):
                raise RuntimeError('Packaged track verification does not match.')
        if args.expected_workflow_sha256:
            source = Path(location) / 'files/lib/newsrs/python/newsrs/workflow_status.py'
            if (not re.fullmatch('[a-f0-9]{64}', args.expected_workflow_sha256) or
                    hashlib.sha256(source.read_bytes()).hexdigest() != args.expected_workflow_sha256):
                raise RuntimeError('Packaged workflow status does not match.')
        if args.expected_orphan_recovery_sha256:
            source = Path(location) / 'files/lib/newsrs/python/newsrs/orphan_results.py'
            if (not re.fullmatch('[a-f0-9]{64}', args.expected_orphan_recovery_sha256) or
                    hashlib.sha256(source.read_bytes()).hexdigest() != args.expected_orphan_recovery_sha256):
                raise RuntimeError('Packaged recovery source does not match.')
        permissions = subprocess.run(['flatpak', 'info', '--user', '--show-permissions', APP_ID, 'prototype'],
                                     env=env, capture_output=True, text=True, check=True).stdout
        manifest = ConfigParser()
        manifest.read_string(permissions)
        context = manifest['Context']
        expected_filesystems = {
            '~/.local/share/localhost-recording-studio/engines/yue2.cpp/build:ro',
            '~/.local/share/localhost-recording-studio/models/yue2-3b/gguf:ro',
        }
        if args.expect_linux_audio_bridge:
            expected_filesystems.add('xdg-run/newsrs-audio:ro')
        actual_filesystems = set(filter(None, context.get('filesystems', '').split(';')))
        if ('network' not in context.get('shared', '') or 'wayland' not in context.get('sockets', '')
                or actual_filesystems != expected_filesystems or context.get('devices', '')):
            raise RuntimeError('Unexpected bundle permissions')
        studio = home / '.local/share/localhost-recording-studio'
        engine = studio / 'engines/yue2.cpp/build'
        models = studio / 'models/yue2-3b/gguf'
        for path in (engine, models, home / '.config/obs-studio', studio / 'private'):
            path.mkdir(parents=True)
        (engine / 'probe').write_text('engine')
        (models / 'probe').write_text('model')
        (home / '.config/obs-studio/probe').write_text('private')
        (studio / 'private/probe').write_text('private')
        identity = subprocess.run(['flatpak', 'run', '--user', '--branch=prototype', '--sandbox', '--no-session-bus',
                                   '--unshare=network', '--nodevice=all', '--env=PYTHONPATH=/app/lib/newsrs/python',
                                   '--command=python3', APP_ID, '-c',
                                   'import json,os; from newsrs.db import default_database_path; '
                                   'print(json.dumps({"home":os.environ["HOME"],"data":str(default_database_path())}))'],
                                  env=env, capture_output=True, text=True, check=True, timeout=20)
        default_paths = json.loads(identity.stdout)
        if not Path(default_paths['data']).is_relative_to(root):
            raise RuntimeError(f'Default application data are not inside the disposable test directory: {default_paths}')
        normal = ['flatpak', 'run', '--user', '--branch=prototype', '--no-session-bus', '--unshare=network',
                  '--nodevice=all', '--nosocket=wayland', '--nosocket=x11', '--nosocket=fallback-x11',
                  '--env=PYTHONPATH=/app/lib/newsrs/python', '--command=python3', APP_ID, '-c']
        narrow_access = '''from pathlib import Path
h=Path.home()
s=h/".local/share/localhost-recording-studio"
paths=(s/"engines/yue2.cpp/build/probe",s/"models/yue2-3b/gguf/probe")
assert [p.read_text() for p in paths]==["engine","model"]
for p in paths:
 try:
  p.write_text("changed")
 except OSError:
  pass
 else:
  raise AssertionError("Studio mount is writable")
assert not (s/"private/probe").exists()
assert not (h/".config/obs-studio/probe").exists()
'''
        subprocess.run([*normal, narrow_access], env=env, capture_output=True, text=True, check=True, timeout=20)
        assert (engine / 'probe').read_text() == 'engine' and (models / 'probe').read_text() == 'model'
        write_marker = ('from newsrs.db import default_database_path; from pathlib import Path; import sys; '
                        'p=default_database_path().parent; '
                        'assert p.is_relative_to(Path(sys.argv[1])), str(p); '
                        'p.mkdir(mode=0o700,parents=True,exist_ok=True); (p/"flatpak-smoke-marker").write_text("test"); print(p)')
        read_marker = ('from newsrs.db import default_database_path; '
                       'assert (default_database_path().parent/"flatpak-smoke-marker").read_text()=="test"')
        marker = subprocess.run([*normal, write_marker, str(root)], env=env, capture_output=True, text=True, check=True, timeout=20)
        expected_data = home / '.var/app' / APP_ID / 'data/newsrs'
        if Path(marker.stdout.strip()) != expected_data:
            raise RuntimeError(f'Unexpected default Flatpak data path: {marker.stdout.strip()}')
        subprocess.run([*normal, read_marker], env=env, capture_output=True, text=True, check=True, timeout=20)
        (commands / 'zenity').write_text('''#!/bin/sh
case "$1" in
 --question) exit 0;;
 --info) : > "$TEST_DIR/ready"; while [ ! -e "$TEST_DIR/stop" ]; do /bin/sleep 0.05; done; exit 0;;
 --error) printf "%s" "$*" > "$TEST_DIR/error"; exit 0;;
 *) exit 1;;
esac
''')
        (commands / 'xdg-open').write_text('#!/bin/sh\nprintf "%s" "$1" > "$TEST_DIR/url"\n')
        for path in commands.iterdir():
            path.chmod(0o755)
        app_data = root / 'newsrs-data'
        synthetic_job = None
        if args.music_queue_browser:
            app_data.mkdir(mode=0o700)
            seed = subprocess.Popen([sys.executable, str(ROOT / 'tools/probes/music_queue_visibility_server.py'),
                                     '--disposable-test-data', str(app_data)], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, start_new_session=True)
            try:
                ready, _, _ = select.select([seed.stdout], [], [], 60)
                if not ready:
                    raise RuntimeError('Synthetic queue setup timed out.')
                values = json.loads(seed.stdout.readline())
                synthetic_job = values['job_id']
                if not re.fullmatch(r'[a-f0-9-]{36}', synthetic_job):
                    raise RuntimeError('Invalid synthetic job identifier.')
            finally:
                if seed.poll() is None:
                    seed.terminate()
                try:
                    seed.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    seed.kill(); seed.communicate(timeout=5)
        elif args.track_search_browser:
            app_data.mkdir(mode=0o700)
            seed = subprocess.run([sys.executable, str(ROOT / 'tools/probes/track_search_server.py'),
                                   '--seed-only', str(app_data)], capture_output=True, text=True, timeout=60, check=True)
            synthetic_job = json.loads(seed.stdout)['job_id']
            if not re.fullmatch(r'[a-f0-9-]{36}', synthetic_job):
                raise RuntimeError('Invalid synthetic track identifier.')
        elif args.playlist_search_browser:
            app_data.mkdir(mode=0o700)
            seed = subprocess.run([sys.executable, str(ROOT / 'tools/probes/playlist_search_server.py'),
                                   '--seed-only', str(app_data)], capture_output=True, text=True, timeout=180, check=True)
            synthetic_job = json.loads(seed.stdout)['track_id']
            if not re.fullmatch(r'[a-f0-9-]{36}', synthetic_job):
                raise RuntimeError('Invalid synthetic track identifier.')
        elif args.overview_player_browser:
            app_data.mkdir(mode=0o700)
            seed = subprocess.run([sys.executable, str(ROOT / 'tools/probes/overview_player_server.py'),
                                   '--seed-only', str(app_data)], capture_output=True, text=True, timeout=60, check=True)
            synthetic_job = json.loads(seed.stdout)['track_id']
            if not re.fullmatch(r'[a-f0-9-]{36}', synthetic_job):
                raise RuntimeError('Invalid synthetic track identifier.')
        elif args.partial_recovery_browser:
            app_data.mkdir(mode=0o700)
            seed = subprocess.run([sys.executable, str(ROOT / 'tools/probes/partial_recovery_server.py'),
                                   '--seed-only', str(app_data), *(['--with-final'] if args.partial_recovery_final else [])], capture_output=True, text=True, timeout=60, check=True)
            fixture = json.loads(seed.stdout)
            synthetic_job = fixture['job_id']
            if not re.fullmatch(r'[a-f0-9-]{36}', synthetic_job) or not re.fullmatch(r'[a-f0-9]{64}', fixture['expected_sha256']):
                raise RuntimeError('Invalid synthetic partial fixture.')
        elif args.obs_canvas_browser:
            app_data.mkdir(mode=0o700)
            canvas_server = subprocess.Popen([sys.executable, str(ROOT / 'tools/probes/obs_canvas_browser_server.py'),
                                             '--flatpak-test-data', str(app_data)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            def stop_canvas():
                if canvas_server.poll() is None:
                    canvas_server.terminate()
                    try: canvas_server.wait(timeout=10)
                    except subprocess.TimeoutExpired: canvas_server.kill(); canvas_server.wait(timeout=5)
            atexit.register(stop_canvas)
            ready, _, _ = select.select([canvas_server.stdout], [], [], 60)
            if not ready: raise RuntimeError('Synthetic OBS canvas setup timed out.')
            canvas_fixture=json.loads(canvas_server.stdout.readline())
        elif args.backup_verification_browser:
            app_data.mkdir(mode=0o700)
            seed=subprocess.run([sys.executable,str(ROOT/'tools/probes/backup_verification_browser_server.py'),'--seed-only',str(app_data)],capture_output=True,text=True,timeout=60,check=True)
            backup_fixture=json.loads(seed.stdout)
            if not all(re.fullmatch(r'[a-f0-9-]{36}',backup_fixture[key]) for key in ('good','bad')):
                raise RuntimeError('Invalid synthetic backup fixture.')
        queue_browser = None
        track_search_browser = None
        playlist_search_browser = None
        overview_player_browser = None
        partial_recovery_browser = None
        obs_canvas_browser = None
        alerts_freshness_browser = None
        backup_verification_browser = None
        playback_start_timeout_browser = None
        command = ['flatpak', 'run', '--user', '--branch=prototype', '--sandbox', '--no-session-bus',
                   '--share=network', '--nodevice=all', f'--filesystem={root}:rw',
                   f'--env=NEWSRS_DATA_DIR={app_data}', f'--env=TEST_DIR={root}',
                   f'--env=PATH={commands}:/app/bin:/usr/bin:/bin', '--env=PYTHONDONTWRITEBYTECODE=1', APP_ID]
        process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            deadline = time.monotonic() + 30
            while not (root / 'ready').exists() or not (root / 'url').exists():
                if process.poll() is not None:
                    error = (root / 'error').read_text() if (root / 'error').exists() else ''
                    raise RuntimeError(f'Flatpak startup failed: {error}; {process.communicate()[1]}')
                if time.monotonic() > deadline:
                    raise RuntimeError('Flatpak startup timed out')
                time.sleep(0.05)
            url = (root / 'url').read_text()
            if not re.fullmatch(r'http://127\.0\.0\.1:\d+', url):
                raise RuntimeError('Unexpected local address')
            client = build_opener(ProxyHandler({}))

            def request(path, origin=None):
                payload = b'{}' if origin else None
                headers = {'Content-Type': 'application/json', 'Origin': origin} if origin else {}
                try:
                    with client.open(Request(url + path, data=payload, headers=headers), timeout=5) as response:
                        return response.status, response.read()
                except HTTPError as error:
                    return error.code, error.read()

            status, page = request('/')
            assert status == 200 and b'<html' in page.lower()
            if args.expected_ui_sha256:
                match = re.search(rb'<script[^>]+src="(/assets/[^"]+\.js)"', page)
                assert match and re.fullmatch('[a-f0-9]{64}', args.expected_ui_sha256)
                script_status, script = request(match.group(1).decode('ascii'))
                assert script_status == 200 and hashlib.sha256(script).hexdigest() == args.expected_ui_sha256
            if args.expected_ui_css_sha256:
                match = re.search(rb'<link[^>]+href="(/assets/[^"]+\.css)"', page)
                assert match and re.fullmatch('[a-f0-9]{64}', args.expected_ui_css_sha256)
                css_status, css = request(match.group(1).decode('ascii'))
                assert css_status == 200 and hashlib.sha256(css).hexdigest() == args.expected_ui_css_sha256
            assert json.loads(request('/api/v1/health')[1])['service'] == 'newsrs-backend'
            if args.check_lyric_source_filter:
                articles = json.loads(request('/api/v1/articles?decision=selected&current_only=true')[1])
                assert len(articles) == 1
                article = articles[0]
                status, body = request('/api/v1/lyrics?source_article_id=' + article['id'])
                related = json.loads(body)
                assert status == 200 and len(related) == 1 and related[0]['source']['article_id'] == article['id']
                assert json.loads(request('/api/v1/lyrics?source_article_id=nonexistent')[1]) == []
            if args.check_model_removal:
                model_dir = app_data / 'models/yue2-gguf/e630f2b8f6aedf8254c3186438633c1b5eeaf80a'
                model_dir.mkdir(parents=True, mode=0o700)
                model_dir.parent.chmod(0o700); model_dir.parent.parent.chmod(0o700)
                model = model_dir / 'YuE2-3B-Q8_0.gguf'
                other = model_dir / 'YuE2-3B-Q6_K.gguf'
                vae = model_dir / 'YuE2-Vae-F32.gguf'
                for file in (model, other, vae):
                    file.write_bytes(b'synthetic model'); file.chmod(0o600)
                catalog = json.loads(request('/api/v1/models')[1])
                selected = next(item for item in catalog['variants'] if item['model'] == 'yue2-3b-q8_0')
                payload = json.dumps({'model': selected['model'], 'confirm': True,
                                      'expected_identity': selected['sources'][1]['removal_identity']}).encode()
                def remove():
                    try:
                        with client.open(Request(url + '/api/v1/models/managed/remove', data=payload,
                                headers={'Content-Type': 'application/json'}, method='POST'), timeout=5) as response:
                            return response.status, json.loads(response.read())
                    except HTTPError as error:
                        return error.code, json.loads(error.read())
                lock = os.open(app_data / '.music-worker.lock', os.O_CREAT | os.O_RDWR, 0o600)
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    assert remove()[0] == 409 and model.exists()
                finally:
                    os.close(lock)
                status, result = remove()
                assert status == 200 and result['removed_bytes'] == 15 and not model.exists()
                assert other.read_bytes() == b'synthetic model' and vae.read_bytes() == b'synthetic model'
            if args.expected_system_metrics_sha256:
                status, body = request('/api/v1/system/metrics'); metrics = json.loads(body)
                assert status == 200 and metrics['cpu']['source'] == '/proc/stat'
                assert metrics['cpu']['utilization_percent'] is not None and metrics['memory']['values']['total_bytes'] > 0
                assert json.loads(request('/api/v1/alerts')[1])['checks']['disk'] == 'available'
            if args.check_visual_asset_delete:
                png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQaPgAAAIkAYFvkeRkAAAAAElFTkSuQmCC')
                def upload():
                    with client.open(Request(url + '/api/v1/visual/assets', data=png,
                            headers={'Content-Type': 'application/octet-stream', 'X-NewsRS-Title': 'Synthetic'}, method='POST'), timeout=5) as response:
                        assert response.status == 201
                        return json.loads(response.read())['id']
                used, unused = upload(), upload()
                body = json.dumps({'name': 'Synthetic', 'items': [{'asset_id': used}]}).encode()
                with client.open(Request(url + '/api/v1/visual/scenes', data=body,
                        headers={'Content-Type': 'application/json'}, method='POST'), timeout=5) as response:
                    assert response.status == 201
                try:
                    client.open(Request(url + '/api/v1/visual/assets/' + used, method='DELETE'), timeout=5)
                    raise AssertionError('Referenced asset was removed')
                except HTTPError as error:
                    assert error.code == 409
                with client.open(Request(url + '/api/v1/visual/assets/' + unused, method='DELETE'), timeout=5) as response:
                    outcome = json.loads(response.read())
                    assert response.status == 200 and outcome['file_removed'] and outcome['directory_synced']
                assert (app_data / 'visual-assets' / (used + '.bin')).is_file()
                assert not (app_data / 'visual-assets' / (unused + '.bin')).exists()
            if args.expected_model_sources_sha256:
                catalog = json.loads(request('/api/v1/models')[1])
                assert {v['model'] for v in catalog['variants']} == {'yue2-3b-q8_0', 'yue2-3b-q5_k_m', 'yue2-3b-q6_k'}
                assert {v['model'] for v in json.loads(request('/api/v1/music/runtime')[1])['variants']} == {v['model'] for v in catalog['variants']}
            if args.check_visual_bridge:
                from visual_bridge_smoke import start_visual_probe
                visual_port = start_visual_probe(client, url)
            if args.expect_vst3_unavailable:
                status_code, status_body = request('/api/v1/vst3/status')
                assert status_code == 200 and json.loads(status_body) == {'available': False}
            music = json.loads(request('/api/v1/music/runtime')[1])
            assert music['worker_mode'] == 'external' and music['external_worker']['state'] != 'recent'
            assert request('/api/v1/feeds', url)[0] == 422
            assert request('/api/v1/feeds', 'https://example.org')[0] == 403
            if args.music_queue_browser:
                browser_env = {'HOME': str(home), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                               'NODE_PATH': os.environ.get('NODE_PATH', '')}
                browser = subprocess.run(['node', str(ROOT / 'tools/probes/flatpak_music_queue_browser.cjs')],
                    input=json.dumps({'url': url, 'job_id': synthetic_job, 'chromium': str(args.chromium),
                                      'expect_ace_unavailable':args.expect_ace_unavailable}) + '\n',
                    capture_output=True, text=True, env=browser_env, timeout=120)
                if browser.returncode:
                    raise RuntimeError('Disposable queue browser failed: ' + browser.stderr[-1500:])
                queue_browser = json.loads(browser.stdout)
                if queue_browser.get('ok') is not True:
                    raise RuntimeError('Disposable queue browser returned an invalid result.')
            if args.track_search_browser:
                browser_env = {'HOME': str(home), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                               'NODE_PATH': os.environ.get('NODE_PATH', '')}
                browser = subprocess.run(['node', str(ROOT / 'tools/probes/track_search_browser.cjs'),
                    '--run-disposable-browser', '--chromium', str(args.chromium),
                    '--external-synthetic-origin', url, '--expected-track-id', synthetic_job],
                    capture_output=True, text=True, env=browser_env, timeout=90)
                if browser.returncode:
                    raise RuntimeError('Disposable track search browser failed: ' + browser.stderr[-1500:])
                track_search_browser = json.loads(browser.stdout)
                if track_search_browser.get('ok') is not True or track_search_browser.get('packaged_flatpak') is not True:
                    raise RuntimeError('Disposable track search browser returned an invalid result.')
            if args.playlist_search_browser:
                browser_env = {'HOME': str(home), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                               'NODE_PATH': os.environ.get('NODE_PATH', '')}
                browser = subprocess.run(['node', str(ROOT / 'tools/probes/playlist_search_browser.cjs'),
                    '--run-disposable-browser', '--chromium', str(args.chromium),
                    '--external-synthetic-origin', url, '--expected-track-id', synthetic_job],
                    capture_output=True, text=True, env=browser_env, timeout=120)
                if browser.returncode:
                    raise RuntimeError('Disposable playlist search browser failed: ' + browser.stderr[-2500:])
                playlist_search_browser = json.loads(browser.stdout)
                if playlist_search_browser.get('ok') is not True or playlist_search_browser.get('packaged_flatpak') is not True:
                    raise RuntimeError('Disposable playlist search browser returned an invalid result.')
            if args.backup_verification_browser:
                browser_env={'HOME':str(home),'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','NODE_PATH':os.environ.get('NODE_PATH','')}
                browser=subprocess.run(['node',str(ROOT/'tools/probes/backup_verification_browser.cjs'),'--run-disposable-browser','--chromium',str(args.chromium),'--flatpak-fixture','--url',url,'--good',backup_fixture['good'],'--bad',backup_fixture['bad']],capture_output=True,text=True,env=browser_env,timeout=120)
                if browser.returncode: raise RuntimeError('Disposable backup verification browser failed: '+browser.stderr[-2500:])
                backup_verification_browser=json.loads(browser.stdout)
                if backup_verification_browser.get('ok') is not True or backup_verification_browser.get('packaged_flatpak') is not True:raise RuntimeError('Invalid backup verification result.')
            if args.alerts_freshness_browser:
                browser_env={'HOME':str(home),'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','NODE_PATH':os.environ.get('NODE_PATH','')}
                browser=subprocess.run(['node',str(ROOT / 'tools/probes/alerts_freshness_flatpak_browser.cjs'),
                    '--run-disposable-browser','--chromium',str(args.chromium),'--url',url],capture_output=True,text=True,env=browser_env,timeout=120)
                if browser.returncode: raise RuntimeError('Disposable alerts freshness browser failed: '+browser.stderr[-2500:])
                alerts_freshness_browser=json.loads(browser.stdout)
                if alerts_freshness_browser.get('ok') is not True or alerts_freshness_browser.get('packaged_flatpak') is not True:
                    raise RuntimeError('Invalid alerts freshness result.')
            if args.obs_canvas_browser:
                browser_env={'HOME':str(home),'PATH':'/usr/bin:/bin','LANG':'C.UTF-8','NODE_PATH':os.environ.get('NODE_PATH','')}
                browser=subprocess.run(['node',str(ROOT / 'tools/probes/obs_canvas_browser.cjs'),'--run-disposable-browser',
                    '--chromium',str(args.chromium),'--flatpak-fixture','--url',url,'--test-url',canvas_fixture['origin'],
                    '--obs-port',str(canvas_fixture['port']),'--scene',canvas_fixture['scene'],'--audio',canvas_fixture['audio']],
                    capture_output=True,text=True,env=browser_env,timeout=120)
                if browser.returncode: raise RuntimeError('Disposable OBS canvas browser failed: '+browser.stderr[-2500:])
                obs_canvas_browser=json.loads(browser.stdout)
                if obs_canvas_browser.get('ok') is not True or obs_canvas_browser.get('packaged_flatpak') is not True:
                    raise RuntimeError('Invalid OBS canvas browser result.')
            if args.partial_recovery_browser:
                browser_env = {'HOME': str(home), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                               'NODE_PATH': os.environ.get('NODE_PATH', '')}
                browser = subprocess.run(['node', str(ROOT / 'tools/probes/partial_recovery_browser.cjs'),
                    '--run-disposable-browser', '--chromium', str(args.chromium), '--flatpak-fixture',
                    '--url', url, '--job-id', synthetic_job, '--expected-sha256', fixture['expected_sha256'], '--completed-id', fixture['completed_id'],
                    *(['--with-final'] if args.partial_recovery_final else [])],
                    capture_output=True, text=True, env=browser_env, timeout=120)
                if browser.returncode:
                    raise RuntimeError('Disposable partial recovery browser failed: ' + browser.stderr[-2500:])
                partial_recovery_browser = json.loads(browser.stdout)
                if partial_recovery_browser.get('ok') is not True or partial_recovery_browser.get('packaged_flatpak') is not True or partial_recovery_browser.get('completed_link_cleanup') is not True:
                    raise RuntimeError('Disposable partial recovery browser returned an invalid result.')
            if args.overview_player_browser:
                browser_env = {'HOME': str(home), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                               'NODE_PATH': os.environ.get('NODE_PATH', '')}
                browser = subprocess.run(['node', str(ROOT / 'tools/probes/overview_player_browser.cjs'),
                    '--run-disposable-browser', '--chromium', str(args.chromium),
                    '--external-synthetic-origin', url, '--expected-track-id', synthetic_job,
                    '--artifact-directory', str(app_data / 'music-artifacts')],
                    capture_output=True, text=True, env=browser_env, timeout=240)
                if browser.returncode:
                    raise RuntimeError('Disposable overview player browser failed: ' + browser.stderr[-2500:])
                overview_player_browser = json.loads(browser.stdout)
                if overview_player_browser.get('ok') is not True or overview_player_browser.get('packaged_flatpak') is not True or overview_player_browser.get('unsafe_directory_warning_and_recovery') is not True:
                    raise RuntimeError('Disposable overview player browser returned an invalid result.')
                if args.playback_start_timeout_browser:
                    browser = subprocess.run(['node', str(ROOT / 'tools/probes/playlist_start_timeout_browser.cjs'),
                        '--run-disposable-browser', '--chromium', str(args.chromium),
                        '--external-synthetic-origin', url, '--expected-track-id', synthetic_job],
                        capture_output=True, text=True, env=browser_env, timeout=110)
                    if browser.returncode:
                        raise RuntimeError('Disposable playback timeout browser failed: ' + browser.stderr[-2500:])
                    playback_start_timeout_browser = json.loads(browser.stdout)
                    if playback_start_timeout_browser.get('ok') is not True or playback_start_timeout_browser.get('packaged_flatpak') is not True:
                        raise RuntimeError('Disposable playback timeout browser returned an invalid result.')
            (root / 'stop').touch()
            _, stderr = process.communicate(timeout=45)
            assert process.returncode == 0, stderr
            with socket.socket() as probe:
                probe.settimeout(1)
                assert probe.connect_ex(('127.0.0.1', int(url.rsplit(':', 1)[1]))) != 0
            if args.check_visual_bridge:
                with socket.socket() as probe:
                    probe.settimeout(1)
                    assert probe.connect_ex(('127.0.0.1', visual_port)) != 0, 'Visual bridge still listening'
            assert (app_data / 'newsrs.sqlite3').is_file()
        finally:
            if process.poll() is None:
                (root / 'stop').touch()
                try:
                    process.wait(timeout=45)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=10)
            if args.obs_canvas_browser:
                stop_canvas()
        print(json.dumps({'bundle_sha256': digest, 'disposable_user_installation': True,
                          'music_queue_browser': queue_browser, 'track_search_browser': track_search_browser,
                          'playlist_search_browser': playlist_search_browser,
                          'overview_player_browser': overview_player_browser,
                          'partial_recovery_browser': partial_recovery_browser,
                          'obs_canvas_browser': obs_canvas_browser,
                          'alerts_freshness_browser': alerts_freshness_browser,
                          'backup_verification_browser': backup_verification_browser,
                          'backup_sources_hash_checked': bool(args.expected_backup_api_sha256 and args.expected_backup_bundle_sha256 and args.expected_backup_cleanup_sha256),
                          'alerts_source_hash_checked': bool(args.expected_alerts_sha256),
                          'playback_start_timeout_browser': playback_start_timeout_browser,
                          'lyric_source_filter_checked': args.check_lyric_source_filter,
                          'lyrics_source_hash_checked': bool(args.expected_lyrics_sha256),
                          'lyric_generation_source_hash_checked': bool(args.expected_lyric_generation_sha256),
                          'music_api_source_hash_checked': bool(args.expected_music_api_sha256),
                          'linux_metrics_checked': bool(args.expected_system_metrics_sha256),
                          'visual_asset_delete_checked': args.check_visual_asset_delete,
                          'synthetic_model_removal_checked': args.check_model_removal,
                          'visual_media_source_hash_checked': bool(args.expected_visual_media_sha256),
                          'orphan_recovery_source_hash_checked': bool(args.expected_orphan_recovery_sha256),
                          'visual_bridge_and_shutdown_checked': args.check_visual_bridge,
                          'visual_sources_hash_checked': all((args.expected_visual_runtime_sha256, args.expected_visual_supervisor_sha256, args.expected_visual_bridge_sha256, args.expected_visual_js_sha256)),
                          'vst3_library_sources_hash_checked': all((args.expected_vst3_api_sha256, args.expected_vst3_schema_sha256, args.expected_playlist_sha256, args.expected_tracks_sha256)),
                          'vst3_recovery_sources_hash_checked': all((args.expected_vst3_publication_sha256, args.expected_vst3_publication_schema_sha256)),
                          'model_sources_and_variant_api_checked': bool(args.expected_model_sources_sha256),
                          'acestep_sources_hash_checked': bool(args.expected_acestep_sources_sha256),
                          'system_installation': False, 'local_ui_and_api': True,
                          'ui_asset_hash_checked': bool(args.expected_ui_sha256),
                          'ui_css_hash_checked': bool(args.expected_ui_css_sha256),
                          'track_source_hash_checked': bool(args.expected_tracks_sha256),
                          'agent_source_hash_checked': bool(args.expected_agent_sha256),
                          'agent_obs_source_hash_checked': bool(args.expected_agent_obs_sha256),
                          'obs_stream_control_source_hash_checked': bool(args.expected_obs_stream_control_sha256),
                          'hls_source_hash_checked': bool(args.expected_hls_sha256),
                          'live_source_hash_checked': bool(args.expected_live_sha256),
                          'playback_bridge_hash_checked': bool(args.expected_playback_bridge_sha256),
                          'supervisor_hash_checked': bool(args.expected_supervisor_sha256),
                          'playback_lease_hash_checked': bool(args.expected_playback_lease_sha256),
                          'hls_runtime_hash_checked': bool(args.expected_hls_runtime_sha256),
                          'obs_scene_hash_checked': bool(args.expected_obs_scene_sha256),
                          'obs_scene_control_hash_checked': bool(args.expected_obs_scene_control_sha256),
                          'mcp_source_hash_checked': bool(args.expected_mcp_sha256),
                          'vst3_unavailable_checked': args.expect_vst3_unavailable,
                          'default_data_in_disposable_directory': True,
                          'default_data_persists_between_runs': True,
                          'default_data_matches_host_companion': True,
                          'studio_directories_read_only': True, 'obs_and_other_studio_files_hidden': True,
                          'audio_bridge_read_only_permission_checked': args.expect_linux_audio_bridge,
                          'external_worker_mode': True, 'external_worker_running': False,
                          'foreign_origin_refused': True, 'port_closed_on_exit': True,
                          'fake_dialogs_and_default_browser_launcher': True,
                          'explicit_real_browser_tested': bool(queue_browser or track_search_browser or playlist_search_browser or overview_player_browser or partial_recovery_browser or obs_canvas_browser or alerts_freshness_browser or backup_verification_browser),
                          'actual_obs_started': False}, indent=2))


if __name__ == '__main__':
    main()
