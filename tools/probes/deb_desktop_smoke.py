#!/usr/bin/env python3
"""Exercise an extracted DEB desktop launcher with disposable data and fake UI commands."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--expected-ui-sha256')
    parser.add_argument('--expected-ui-css-sha256')
    parser.add_argument('--expected-tracks-sha256')
    parser.add_argument('--expected-agent-sha256')
    parser.add_argument('--expected-agent-obs-sha256')
    parser.add_argument('--expected-hls-sha256')
    parser.add_argument('--expected-live-sha256')
    parser.add_argument('--expected-playback-bridge-sha256')
    parser.add_argument('--expected-supervisor-sha256')
    parser.add_argument('--expected-playback-lease-sha256')
    parser.add_argument('--expected-hls-runtime-sha256')
    parser.add_argument('--expected-obs-vst-sha256')
    parser.add_argument('--expected-obs-scene-sha256')
    parser.add_argument('--expected-obs-scene-control-sha256')
    parser.add_argument('--expected-mcp-sha256')
    parser.add_argument('--check-visual-bridge', action='store_true')
    parser.add_argument('--expected-visual-runtime-sha256')
    parser.add_argument('--expected-visual-supervisor-sha256')
    parser.add_argument('--expected-visual-bridge-sha256')
    parser.add_argument('--expected-visual-js-sha256')
    parser.add_argument('--expected-vst3-api-sha256')
    parser.add_argument('--expected-system-metrics-sha256')
    parser.add_argument('--expected-vst3-schema-sha256')
    parser.add_argument('--expected-vst3-publication-sha256')
    parser.add_argument('--expected-vst3-publication-schema-sha256')
    parser.add_argument('--expected-model-sources-sha256')
    parser.add_argument('--expected-playlist-sha256')
    parser.add_argument('--vst3-host', type=Path)
    parser.add_argument('--vst3-host-sha256')
    parser.add_argument('--vst3-plugin', type=Path)
    parser.add_argument('--vst3-plugin-sha256')
    parser.add_argument('--run-synthetic-local', action='store_true')
    args = parser.parse_args()
    if not args.run_synthetic_local:
        parser.error('Pass --run-synthetic-local to start the disposable local service.')
    vst = (args.vst3_host, args.vst3_host_sha256, args.vst3_plugin, args.vst3_plugin_sha256)
    if any(vst) and not all(vst):
        parser.error('VST3 smoke requires both explicit fixture paths and their hashes.')
    if all(vst):
        host = args.vst3_host.resolve(strict=True)
        plugin = args.vst3_plugin.resolve(strict=True)
        binary = plugin / 'Contents/x86_64-linux' / f'{plugin.stem}.so'
        if (hashlib.sha256(host.read_bytes()).hexdigest() != args.vst3_host_sha256 or
                hashlib.sha256(binary.read_bytes()).hexdigest() != args.vst3_plugin_sha256):
            parser.error('VST3 fixture hash does not match.')
    package = args.package.resolve(strict=True)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    if not re.fullmatch('[a-f0-9]{64}', args.expected_sha256) or digest != args.expected_sha256:
        parser.error('Package hash does not match.')

    with tempfile.TemporaryDirectory(prefix='newsrs-deb-desktop-') as directory:
        root = Path(directory)
        extracted = root / 'extracted'
        home = root / 'home'
        commands = root / 'bin'
        for path in (extracted, home, commands):
            path.mkdir()
        subprocess.run(['dpkg-deb', '--extract', str(package), str(extracted)], check=True)
        if args.expected_model_sources_sha256:
            digest_sources = hashlib.sha256()
            for name in ('model_catalog.py', 'model_downloads.py', 'models_api.py', 'music_api.py', 'music_daemon.py', 'music_runtime.py', 'music_watch.py'):
                digest_sources.update(name.encode('ascii') + b'\0')
                digest_sources.update((extracted / 'usr/lib/newsrs-prototype/python/newsrs' / name).read_bytes())
            if not re.fullmatch('[a-f0-9]{64}', args.expected_model_sources_sha256) or digest_sources.hexdigest() != args.expected_model_sources_sha256:
                raise RuntimeError('Packaged model sources do not match.')
        for name, expected in (('agent_audio_api.py', args.expected_agent_sha256),
                               ('agent_obs_video.py', args.expected_agent_obs_sha256),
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
                               ('vst3_derivation_schema.py', args.expected_vst3_schema_sha256),
                               ('vst3_publication.py', args.expected_vst3_publication_sha256),
                               ('vst3_publication_schema.py', args.expected_vst3_publication_schema_sha256),
                               ('playlist.py', args.expected_playlist_sha256),
                               ('obs_hls_runtime.py', args.expected_hls_runtime_sha256),
                               ('obs_vst.py', args.expected_obs_vst_sha256),
                               ('obs_scene.py', args.expected_obs_scene_sha256),
                               ('obs_scene_control.py', args.expected_obs_scene_control_sha256),
                               ('mcp_audio_server.py', args.expected_mcp_sha256)):
            if expected:
                source = extracted / 'usr/lib/newsrs-prototype/python/newsrs' / name
                if not re.fullmatch('[a-f0-9]{64}', expected) or hashlib.sha256(source.read_bytes()).hexdigest() != expected:
                    raise RuntimeError('Packaged agent source does not match.')
        if args.expected_visual_js_sha256:
            visual = extracted / 'usr/share/newsrs-prototype/visual/visual.js'
            if not re.fullmatch('[a-f0-9]{64}', args.expected_visual_js_sha256) or hashlib.sha256(visual.read_bytes()).hexdigest() != args.expected_visual_js_sha256:
                raise RuntimeError('Packaged visual output does not match.')
        if args.expected_tracks_sha256:
            source = extracted / 'usr/lib/newsrs-prototype/python/newsrs/tracks.py'
            if (not re.fullmatch('[a-f0-9]{64}', args.expected_tracks_sha256) or
                    hashlib.sha256(source.read_bytes()).hexdigest() != args.expected_tracks_sha256):
                raise RuntimeError('Packaged track verification does not match.')
        desktop_file = extracted / 'usr/share/applications/newsrs-prototype.desktop'
        subprocess.run(['desktop-file-validate', str(desktop_file)], check=True)
        assert 'Exec=/usr/bin/newsrs-prototype desktop' in desktop_file.read_text()
        zenity = commands / 'zenity'
        zenity.write_text('''#!/bin/sh
case "$1" in
 --question) [ "$TEST_ANSWER" = yes ]; exit $?;;
 --info) : > "$TEST_DIR/ready"; while [ ! -e "$TEST_DIR/stop" ]; do /bin/sleep 0.05; done; exit 0;;
 --error) printf "%s" "$*" > "$TEST_DIR/error"; exit 0;;
 *) exit 1;;
esac
''')
        opener = commands / 'xdg-open'
        opener.write_text('#!/bin/sh\nprintf "%s" "$1" > "$TEST_DIR/url"\n')
        zenity.chmod(0o755)
        opener.chmod(0o755)
        data = root / 'data'
        env = {'HOME': str(home), 'PATH': f'{commands}:/usr/bin:/bin', 'LANG': 'C.UTF-8',
               'NEWSRS_DATA_DIR': str(data), 'TEST_DIR': str(root), 'TEST_ANSWER': 'no',
               'PYTHONDONTWRITEBYTECODE': '1'}
        launch = [str(extracted / 'usr/bin/newsrs-prototype'), 'desktop']
        declined = subprocess.run(launch, env=env, capture_output=True, timeout=15)
        assert declined.returncode == 0 and not data.exists(), 'Declined setup created data'

        env['TEST_ANSWER'] = 'yes'
        process = subprocess.Popen(launch, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   text=True, start_new_session=True)
        try:
            deadline = time.monotonic() + 25
            while not (root / 'ready').exists() or not (root / 'url').exists():
                if process.poll() is not None:
                    error = (root / 'error').read_text() if (root / 'error').exists() else ''
                    raise RuntimeError('Desktop startup failed: ' + error)
                if time.monotonic() > deadline:
                    raise RuntimeError('Desktop startup timed out')
                time.sleep(0.05)
            url = (root / 'url').read_text()
            assert re.fullmatch(r'http://127\.0\.0\.1:\d+', url)
            http = build_opener(ProxyHandler({}))

            def request(path, origin=None):
                payload = b'{}' if origin else None
                headers = {'Content-Type': 'application/json', 'Origin': origin} if origin else {}
                try:
                    with http.open(Request(url + path, data=payload, headers=headers), timeout=5) as response:
                        return response.status, response.read()
                except HTTPError as error:
                    return error.code, error.read()

            status, page = request('/')
            assert status == 200 and b'<html' in page.lower(), 'Packaged UI unavailable'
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
            if args.expected_system_metrics_sha256:
                status, body = request('/api/v1/system/metrics'); metrics = json.loads(body)
                assert status == 200 and metrics['cpu']['source'] == '/proc/stat'
                assert metrics['cpu']['utilization_percent'] is not None and metrics['memory']['values']['total_bytes'] > 0
                assert json.loads(request('/api/v1/alerts')[1])['checks']['disk'] == 'available'
            if args.expected_model_sources_sha256:
                catalog = json.loads(request('/api/v1/models')[1])
                assert {v['model'] for v in catalog['variants']} == {'yue2-3b-q8_0', 'yue2-3b-q5_k_m', 'yue2-3b-q6_k'}
                assert {v['model'] for v in json.loads(request('/api/v1/music/runtime')[1])['variants']} == {v['model'] for v in catalog['variants']}
            if args.check_visual_bridge:
                from visual_bridge_smoke import start_visual_probe
                visual_port = start_visual_probe(http, url)
            if all(vst):
                payload = json.dumps({'host_path':str(host),'plugin_path':str(plugin),'confirmed':True}).encode()
                scan = Request(url + '/api/v1/vst3/scan', data=payload, method='POST',
                               headers={'Content-Type':'application/json','Origin':url})
                with http.open(scan, timeout=35) as result:
                    values = json.load(result)
                matches = [item for item in values['classes']
                           if item['class_id'] == '647370206B31732020202020756E7363']
                assert len(matches) == 1 and matches[0]['name'] == 'Compressor Stereo'
                assert values['compatibility_verified'] is False
            assert request('/api/v1/feeds', url)[0] == 422
            assert request('/api/v1/feeds', 'http://localhost:5173')[0] == 403
            assert request('/api/v1/feeds', 'https://example.org')[0] == 403
            duplicate = subprocess.run(launch, env=env, capture_output=True, timeout=15)
            assert duplicate.returncode == 1 and 'už s touto databází běží' in (root / 'error').read_text()
            (root / 'stop').touch()
            _, stderr = process.communicate(timeout=45)
            assert process.returncode == 0, stderr
            port = int(url.rsplit(':', 1)[1])
            with socket.socket() as probe:
                probe.settimeout(1)
                assert probe.connect_ex(('127.0.0.1', port)) != 0, 'Service still listening'
            if args.check_visual_bridge:
                with socket.socket() as probe:
                    probe.settimeout(1)
                    assert probe.connect_ex(('127.0.0.1', visual_port)) != 0, 'Visual bridge still listening'
        finally:
            if process.poll() is None:
                (root / 'stop').touch()
                try:
                    process.wait(timeout=45)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=10)

        old_data = root / 'old'
        old_data.mkdir()
        with sqlite3.connect(old_data / 'newsrs.sqlite3') as database:
            database.execute('CREATE TABLE alembic_version(version_num TEXT)')
            database.execute("INSERT INTO alembic_version VALUES ('old')")
        env['NEWSRS_DATA_DIR'] = str(old_data)
        old = subprocess.run(launch, env=env, capture_output=True, timeout=15)
        assert old.returncode == 1 and 'nemá očekávané schéma' in (root / 'error').read_text()
        with sqlite3.connect(old_data / 'newsrs.sqlite3') as database:
            assert database.execute('SELECT version_num FROM alembic_version').fetchall() == [('old',)]

        print(json.dumps({'package_sha256': digest, 'desktop_file_valid': True,
                          'visual_bridge_and_shutdown_checked': args.check_visual_bridge,
                          'visual_sources_hash_checked': all((args.expected_visual_runtime_sha256, args.expected_visual_supervisor_sha256, args.expected_visual_bridge_sha256, args.expected_visual_js_sha256)),
                          'vst3_library_sources_hash_checked': all((args.expected_vst3_api_sha256, args.expected_vst3_schema_sha256, args.expected_playlist_sha256, args.expected_tracks_sha256)),
                          'vst3_recovery_sources_hash_checked': all((args.expected_vst3_publication_sha256, args.expected_vst3_publication_schema_sha256)),
                          'model_sources_and_variant_api_checked': bool(args.expected_model_sources_sha256),
                          'ui_asset_hash_checked': bool(args.expected_ui_sha256),
                          'ui_css_hash_checked': bool(args.expected_ui_css_sha256),
                          'track_source_hash_checked': bool(args.expected_tracks_sha256),
                          'agent_source_hash_checked': bool(args.expected_agent_sha256),
                          'agent_obs_source_hash_checked': bool(args.expected_agent_obs_sha256),
                          'hls_source_hash_checked': bool(args.expected_hls_sha256),
                          'live_source_hash_checked': bool(args.expected_live_sha256),
                          'playback_bridge_hash_checked': bool(args.expected_playback_bridge_sha256),
                          'supervisor_hash_checked': bool(args.expected_supervisor_sha256),
                          'playback_lease_hash_checked': bool(args.expected_playback_lease_sha256),
                          'hls_runtime_hash_checked': bool(args.expected_hls_runtime_sha256),
                          'obs_vst_hash_checked': bool(args.expected_obs_vst_sha256),
                          'obs_scene_hash_checked': bool(args.expected_obs_scene_sha256),
                          'obs_scene_control_hash_checked': bool(args.expected_obs_scene_control_sha256),
                          'mcp_source_hash_checked': bool(args.expected_mcp_sha256),
                          'vst3_scan_checked': bool(all(vst)), 'linux_metrics_checked': bool(args.expected_system_metrics_sha256),
                          'decline_creates_no_data': True, 'first_run_creates_database': True,
                          'packaged_web_and_api': True, 'foreign_origins_refused': True,
                          'second_instance_refused': True, 'desktop_stop_closes_port': True,
                          'old_database_not_migrated': True, 'real_zenity_or_browser': False,
                          'system_installation': False}, indent=2))


if __name__ == '__main__':
    main()
