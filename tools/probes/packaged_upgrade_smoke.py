#!/usr/bin/env python3
"""Exercise declined and confirmed upgrades in disposable DEB and Flatpak data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import tempfile
import time
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4
import zipfile


APP_ID = 'io.github.LucasHefi.NewsRS'


def package(path: Path, expected: str) -> Path:
    path = path.resolve(strict=True)
    if not re.fullmatch('[a-f0-9]{64}', expected) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('Nesouhlasí kontrolní součet balíku.')
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--old-deb', type=Path, required=True)
    parser.add_argument('--old-sha256', required=True)
    parser.add_argument('--new-deb', type=Path, required=True)
    parser.add_argument('--new-sha256', required=True)
    parser.add_argument('--flatpak', type=Path, required=True)
    parser.add_argument('--flatpak-sha256', required=True)
    parser.add_argument('--old-schema', default='0024_feed_conflict_records')
    parser.add_argument('--new-schema', default='0025_job_retries')
    parser.add_argument('--check-playlist-rules', action='store_true')
    parser.add_argument('--check-playlist-autofill', action='store_true')
    parser.add_argument('--check-vst3-derivations', action='store_true')
    parser.add_argument('--check-vst3-publications', action='store_true')
    parser.add_argument('--check-visual-text-layers', action='store_true')
    parser.add_argument('--check-vst3-parameters', action='store_true')
    parser.add_argument('--check-vst3-tail', action='store_true')
    parser.add_argument('--check-access-history', action='store_true')
    parser.add_argument('--check-alert-thresholds', action='store_true')
    parser.add_argument('--check-alert-history', action='store_true')
    parser.add_argument('--check-agent-lyrics', action='store_true')
    parser.add_argument('--check-agent-jobs', action='store_true')
    parser.add_argument('--check-agent-tracks', action='store_true')
    parser.add_argument('--check-obs-alerts', action='store_true')
    parser.add_argument('--check-agent-scenes', action='store_true')
    parser.add_argument('--check-live-alert-history', action='store_true')
    parser.add_argument('--live-alert-browser', action='store_true')
    parser.add_argument('--alert-history-browser', action='store_true')
    parser.add_argument('--chromium', type=Path)
    parser.add_argument('--check-yue-duration', action='store_true')
    parser.add_argument('--run-synthetic-local', action='store_true')
    args = parser.parse_args()
    if not args.run_synthetic_local:
        parser.error('Pass --run-synthetic-local to run in disposable directories.')
    if not all(re.fullmatch(r'[0-9]{4}_[a-z0-9_]+', value) for value in (args.old_schema, args.new_schema)):
        parser.error('Invalid schema identifier.')
    if args.check_access_history and (args.old_schema != '0040_agent_playlist' or args.new_schema != '0041_access_events'):
        parser.error('Access-history check requires the 0040 to 0041 upgrade.')
    if args.check_alert_thresholds and (args.old_schema != '0041_access_events' or args.new_schema != '0042_alert_thresholds'):
        parser.error('Alert-threshold check requires the 0041 to 0042 upgrade.')
    if args.check_yue_duration and (args.old_schema != '0042_alert_thresholds' or args.new_schema != '0043_yue_duration'):
        parser.error('YuE2-duration check requires the 0042 to 0043 upgrade.')
    if args.check_alert_history and (args.old_schema != '0043_yue_duration' or args.new_schema != '0044_alert_history'):
        parser.error('Alert-history check requires the 0043 to 0044 upgrade.')
    if args.check_agent_lyrics and (args.old_schema != '0044_alert_history' or args.new_schema != '0045_agent_lyrics'):
        parser.error('Agent-lyrics check requires the 0044 to 0045 upgrade.')
    if args.check_agent_jobs and (args.old_schema != '0045_agent_lyrics' or args.new_schema != '0046_agent_job_events'):
        parser.error('Agent-job check requires the 0045 to 0046 upgrade.')
    if args.check_agent_tracks and (args.old_schema != '0046_agent_job_events' or args.new_schema != '0047_agent_track_decisions'):
        parser.error('Agent-track check requires the 0046 to 0047 upgrade.')
    if args.check_obs_alerts and (args.old_schema != '0047_agent_track_decisions' or args.new_schema != '0048_obs_alert_history'):
        parser.error('OBS alert check requires the 0047 to 0048 upgrade.')
    if args.check_agent_scenes and (args.old_schema != '0048_obs_alert_history' or args.new_schema != '0049_agent_scene_revisions'):
        parser.error('Agent scene check requires the 0048 to 0049 upgrade.')
    if args.check_live_alert_history and (args.old_schema != '0049_agent_scene_revisions' or args.new_schema != '0050_live_audio_alerts'):
        parser.error('Live audio history check requires the 0049 to 0050 upgrade.')
    if args.live_alert_browser and (not args.check_live_alert_history or args.chromium is None or not args.chromium.is_absolute() or not args.chromium.is_file()):
        parser.error('Live alert browser check requires the upgrade check and an absolute Chromium path.')
    if args.alert_history_browser and (not args.check_alert_history or args.chromium is None or not args.chromium.is_absolute() or not args.chromium.is_file()):
        parser.error('Alert-history browser test requires the upgrade check and an absolute Chromium path.')
    if args.check_playlist_autofill and (args.check_playlist_rules or args.old_schema != '0029_playback_history' or args.new_schema != '0030_playlist_autofill'):
        parser.error('Autofill check requires the 0029 to 0030 upgrade.')
    if args.check_vst3_derivations and (args.old_schema != '0030_playlist_autofill' or args.new_schema != '0031_vst3_derivations'):
        parser.error('VST3 provenance check requires the 0030 to 0031 upgrade.')
    if args.check_vst3_publications and (args.old_schema != '0031_vst3_derivations' or args.new_schema != '0032_vst3_publications'):
        parser.error('VST3 recovery check requires the 0031 to 0032 upgrade.')
    if args.check_visual_text_layers and (args.old_schema != '0032_vst3_publications' or args.new_schema != '0033_visual_text_layers'):
        parser.error('Text layer check requires the 0032 to 0033 upgrade.')
    if args.check_vst3_parameters and (args.old_schema != '0033_visual_text_layers' or args.new_schema != '0034_vst3_parameters'):
        parser.error('VST3 parameter check requires the 0033 to 0034 upgrade.')
    if args.check_vst3_tail and (args.old_schema != '0034_vst3_parameters' or args.new_schema != '0035_vst3_tail'):
        parser.error('VST3 tail check requires the 0034 to 0035 upgrade.')
    old = package(args.old_deb, args.old_sha256)
    new = package(args.new_deb, args.new_sha256)
    bundle = package(args.flatpak, args.flatpak_sha256)

    with tempfile.TemporaryDirectory(prefix='newsrs-packaged-upgrade-') as temporary:
        root = Path(temporary)
        old_dir, new_dir, home, xdg_data, config, cache, runtime, installation, commands = (
            root / name for name in ('old', 'new', 'home', 'xdg-data', 'config', 'cache', 'runtime', 'installation', 'bin'))
        for path in (old_dir, new_dir, home, xdg_data, config, cache, runtime, installation, commands):
            path.mkdir(mode=0o700)
        for source, destination in ((old, old_dir), (new, new_dir)):
            subprocess.run(['dpkg-deb', '--extract', str(source), str(destination)], check=True)
        env = {'HOME': str(home), 'XDG_DATA_HOME': str(xdg_data), 'XDG_CONFIG_HOME': str(config),
               'XDG_CACHE_HOME': str(cache), 'XDG_RUNTIME_DIR': str(runtime), 'FLATPAK_USER_DIR': str(installation),
               'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent', 'PATH': f'{commands}:/usr/bin:/bin',
               'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1'}
        subprocess.run(['flatpak', 'install', '--user', '--bundle', '--noninteractive', '--no-related',
                        '--no-deps', '--assumeyes', str(bundle)], env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=90)
        location = subprocess.run(['flatpak', 'info', '--user', '--show-location', APP_ID, 'prototype'],
                                  env=env, capture_output=True, text=True, check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(installation.resolve()):
            raise RuntimeError('Flatpak není v dočasné instalaci.')
        zenity = commands / 'zenity'
        zenity.write_text('''#!/bin/sh
case "$1" in
 --question) [ "$TEST_ANSWER" = yes ]; exit $?;;
 --progress) while IFS= read -r line; do :; done; exit 0;;
 --info) case "$*" in
   *"Data byla aktualizována"*) : > "$TEST_DIR/upgrade-notice"; exit 0;;
   *) : > "$TEST_DIR/ready"; while [ ! -e "$TEST_DIR/stop" ]; do /bin/sleep 0.05; done; exit 0;;
  esac;;
 --error) printf "%s" "$*" > "$TEST_DIR/error"; exit 0;;
 *) exit 1;;
esac
''')
        opener = commands / 'xdg-open'
        opener.write_text('#!/bin/sh\nprintf "%s" "$1" > "$TEST_DIR/url"\n')
        zenity.chmod(0o755)
        opener.chmod(0o755)
        results = {}
        for kind in ('deb', 'flatpak'):
            test_root = root / kind
            test_root.mkdir(mode=0o700)
            data = test_root / 'data'
            trial_env = dict(env, NEWSRS_DATA_DIR=str(data), TEST_DIR=str(test_root), TEST_ANSWER='no')
            subprocess.run([str(old_dir / 'usr/bin/newsrs-prototype'), 'init'], env=trial_env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=30)
            database = data / 'newsrs.sqlite3'
            feed_id = str(uuid4())
            scene_id = str(uuid4())
            with sqlite3.connect(database) as db:
                db.create_function('newsrs_casefold', 1, lambda value: value.casefold() if value else '', deterministic=True)
                assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (args.old_schema,)
                if args.check_vst3_derivations:
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='vst3_derivations'").fetchone() is None
                if args.check_vst3_publications:
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='vst3_publications'").fetchone() is None
                stamp = '2026-11-03T00:00:00.000000Z'
                if args.check_alert_thresholds:
                    db.execute("INSERT INTO access_events(created_at,action) VALUES (?, 'login_rejected')", (stamp,))
                if args.check_alert_history:
                    db.execute('INSERT INTO alert_thresholds VALUES (1,1,2048,128,75,90)')
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='alert_events'").fetchone() is None
                if args.check_agent_lyrics:
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='lyric_agent_revisions'").fetchone() is None
                if args.check_agent_jobs:
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='generation_job_agent_events'").fetchone() is None
                if args.check_agent_tracks:
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='track_agent_decisions'").fetchone() is None
                if args.check_obs_alerts:
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='obs_alert_events'").fetchone() is None
                if args.check_agent_scenes:
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='visual_scene_agent_revisions'").fetchone() is None
                    db.execute('INSERT INTO visual_scenes(id,current_revision,created_at,updated_at) VALUES (?,1,?,?)', (scene_id, stamp, stamp))
                    db.execute('INSERT INTO visual_scene_revisions(scene_id,sequence,name,created_at,transition) VALUES (?,1,?,?,?)', (scene_id, 'Původní scéna', stamp, 'cut'))
                if args.check_live_alert_history:
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('live_alert_events','live_alert_observation')").fetchall() == []
                db.execute('INSERT INTO feeds(id,url,title,enabled,created_at,updated_at) VALUES (?,?,?,?,?,?)',
                           (feed_id, 'https://example.org/synthetic', 'Zkušební zdroj', 1, stamp, stamp))
                if args.check_playlist_autofill:
                    db.execute("INSERT INTO playlist_rules (id,repeat,skip_invalid,revision) VALUES ('main',1,0,1)")
                if args.check_visual_text_layers:
                    assert db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='visual_scene_text_layers'").fetchone() is None
                    db.execute('INSERT INTO visual_scenes(id,current_revision,created_at,updated_at) VALUES (?,1,?,?)', (scene_id, stamp, stamp))
                    db.execute('INSERT INTO visual_scene_revisions(scene_id,sequence,name,created_at,transition) VALUES (?,1,?,?,?)', (scene_id, 'Původní scéna', stamp, 'cut'))
                if args.check_vst3_parameters:
                    for table in ('vst3_derivations', 'vst3_publications'):
                        assert 'parameters_json' not in {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
                if args.check_vst3_tail:
                    for table in ('vst3_derivations', 'vst3_publications'):
                        assert 'tail_seconds' not in {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
            if kind == 'deb':
                launch = [str(new_dir / 'usr/bin/newsrs-prototype'), 'desktop']
            else:
                launch = ['flatpak', 'run', '--user', '--branch=prototype', '--sandbox', '--no-session-bus',
                          '--share=network', '--nodevice=all', f'--filesystem={root}:rw',
                          f'--env=NEWSRS_DATA_DIR={data}', f'--env=TEST_DIR={test_root}',
                          '--env=TEST_ANSWER=no', f'--env=PATH={commands}:/app/bin:/usr/bin:/bin',
                          '--env=PYTHONDONTWRITEBYTECODE=1', APP_ID]
            declined = subprocess.run(launch, env=trial_env, capture_output=True, text=True, timeout=30)
            with sqlite3.connect(database) as db:
                assert declined.returncode == 0 and db.execute('SELECT version_num FROM alembic_version').fetchone() == (args.old_schema,)
            assert not (data / 'backups').exists()
            trial_env['TEST_ANSWER'] = 'yes'
            if kind == 'flatpak':
                launch[launch.index('--env=TEST_ANSWER=no')] = '--env=TEST_ANSWER=yes'
            process = subprocess.Popen(launch, env=trial_env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE, text=True, start_new_session=True)
            alert_browser = None
            try:
                deadline = time.monotonic() + 50
                while not (test_root / 'ready').exists() or not (test_root / 'url').exists():
                    if process.poll() is not None:
                        detail = (test_root / 'error').read_text() if (test_root / 'error').exists() else ''
                        raise RuntimeError(f'{kind} upgrade failed: {detail}; {process.communicate()[1]}')
                    if time.monotonic() > deadline:
                        raise RuntimeError(f'{kind} upgrade timed out')
                    time.sleep(.05)
                assert (test_root / 'upgrade-notice').exists()
                address = (test_root / 'url').read_text()
                assert re.fullmatch(r'http://127\.0\.0\.1:\d+', address)
                with build_opener(ProxyHandler({})).open(address + '/api/v1/feeds', timeout=5) as response:
                    feeds = json.load(response)
                assert any(feed['id'] == feed_id and feed['title'] == 'Zkušební zdroj' for feed in feeds)
                if args.check_access_history:
                    with build_opener(ProxyHandler({})).open(address + '/api/v1/access-events', timeout=5) as response:
                        assert json.load(response) == {'events': [], 'next_before': None}
                if args.check_alert_thresholds:
                    http = build_opener(ProxyHandler({}))
                    with http.open(address + '/api/v1/access-events', timeout=5) as response:
                        assert json.load(response)['events'][0]['action'] == 'login_rejected'
                    with http.open(address + '/api/v1/alert-thresholds', timeout=5) as response:
                        assert json.load(response) == {'revision': 0, 'disk_warning_mib': 1024, 'disk_critical_mib': 256, 'gpu_warning_c': 85, 'gpu_critical_c': 95}
                    values = {'revision': 0, 'disk_warning_mib': 2048, 'disk_critical_mib': 128, 'gpu_warning_c': 70, 'gpu_critical_c': 90}
                    req = Request(address + '/api/v1/alert-thresholds', data=json.dumps(values).encode(), method='PUT', headers={'Content-Type': 'application/json', 'Origin': address})
                    with http.open(req, timeout=5) as response:
                        assert json.load(response) == {**values, 'revision': 1}
                if args.check_alert_history:
                    http = build_opener(ProxyHandler({}))
                    deadline = time.monotonic() + 10
                    while True:
                        with http.open(address + '/api/v1/alert-history', timeout=5) as response:
                            history = json.load(response)
                        if history['last_observed_at'] is not None:
                            break
                        if time.monotonic() > deadline:
                            raise RuntimeError('Alert monitor did not record an observation.')
                        time.sleep(.1)
                    assert {item['key'] for item in history['events']} == {'disk','feeds','jobs','gpu_temperature'}
                    if args.alert_history_browser and kind == 'flatpak':
                        browser_env = dict(env, NODE_PATH=os.environ.get('NODE_PATH', ''))
                        browser = subprocess.run(['node', str(Path(__file__).with_name('alert_history_flatpak_browser.cjs')),
                            '--disposable-upgrade', address, str(data), str(args.chromium)], env=browser_env,
                            capture_output=True, text=True, timeout=60)
                        if browser.returncode:
                            raise RuntimeError('Disposable Flatpak browser failed: ' + browser.stderr[-2000:])
                        alert_browser = json.loads(browser.stdout)
                        if alert_browser.get('ok') is not True or alert_browser.get('packaged_flatpak') is not True:
                            raise RuntimeError('Unexpected Flatpak alert history browser result.')
                if args.check_live_alert_history:
                    http = build_opener(ProxyHandler({}))
                    deadline = time.monotonic() + 15
                    while True:
                        with http.open(address + '/api/v1/live-alert-history', timeout=5) as response:
                            live_history = json.load(response)
                        if live_history['last_observed_at'] is not None:
                            break
                        if time.monotonic() > deadline: raise RuntimeError('Live audio monitor did not record an observation.')
                        time.sleep(.1)
                    assert {(item['key'], item['state']) for item in live_history['events']} == {('audio','stopped'),('effect','stopped')}
                    if args.live_alert_browser:
                        browser_env = dict(env, NODE_PATH=os.environ.get('NODE_PATH', ''))
                        browser = subprocess.run(['node', str(Path(__file__).with_name('live_alert_upgrade_browser.cjs')),
                            '--disposable-upgrade', address, str(data), str(args.chromium)], env=browser_env,
                            capture_output=True, text=True, timeout=60)
                        if browser.returncode: raise RuntimeError('Disposable live history browser failed: ' + browser.stderr[-2000:])
                        if json.loads(browser.stdout).get('ok') is not True: raise RuntimeError('Unexpected live history browser result.')
                with sqlite3.connect(database) as db:
                    assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (args.new_schema,)
                    if args.check_agent_scenes:
                        assert db.execute('SELECT count(*) FROM visual_scene_agent_revisions').fetchone() == (0,)
                        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
                    if args.check_access_history:
                        assert db.execute('SELECT count(*) FROM access_events').fetchone() == (0,)
                    if args.check_alert_thresholds:
                        assert db.execute('SELECT revision,disk_warning_mib FROM alert_thresholds').fetchone() == (1, 2048)
                        assert db.execute('SELECT count(*) FROM access_events').fetchone() == (1,)
                    if args.check_alert_history:
                        assert db.execute('SELECT revision,disk_warning_mib FROM alert_thresholds').fetchone() == (1, 2048)
                        assert db.execute('SELECT count(*) FROM alert_observation_state').fetchone() == (4,)
                    if args.check_agent_lyrics:
                        assert db.execute('SELECT count(*) FROM lyric_agent_revisions').fetchone() == (0,)
                    if args.check_agent_jobs:
                        assert db.execute('SELECT count(*) FROM generation_job_agent_events').fetchone() == (0,)
                    if args.check_agent_tracks:
                        assert db.execute('SELECT count(*) FROM track_agent_decisions').fetchone() == (0,)
                    if args.check_obs_alerts:
                        assert db.execute('SELECT count(*) FROM obs_alert_events').fetchone() == (0,)
                        assert db.execute('SELECT count(*) FROM obs_alert_monitor').fetchone() == (0,)
                    if args.check_yue_duration:
                        column = {row[1]: row for row in db.execute('PRAGMA table_info(generation_jobs)')}['prevent_early_end']
                        assert column[3:5] == (1, '0')
                    if args.check_vst3_derivations:
                        assert db.execute('SELECT count(*) FROM vst3_derivations').fetchone() == (0,)
                    if args.check_vst3_publications:
                        assert db.execute('SELECT count(*) FROM vst3_publications').fetchone() == (0,)
                    if args.check_vst3_parameters:
                        for table in ('vst3_derivations', 'vst3_publications'):
                            columns = {row[1]: row for row in db.execute(f'PRAGMA table_info({table})')}
                            assert columns['parameters_json'][3:5] == (1, "'[]'")
                    if args.check_vst3_tail:
                        for table in ('vst3_derivations', 'vst3_publications'):
                            columns = {row[1]: row for row in db.execute(f'PRAGMA table_info({table})')}
                            assert columns['tail_seconds'][3:5] == (1, '0')
                if args.check_playlist_rules:
                    http = build_opener(ProxyHandler({}))
                    with http.open(address + '/api/v1/playlist/rules', timeout=5) as response:
                        expected = {'repeat': False, 'skip_invalid': False, 'revision': 0}
                        if int(args.new_schema[:4]) >= 30: expected['auto_add_approved'] = False
                        assert json.load(response) == expected
                    payload = json.dumps({'repeat': True, 'skip_invalid': False, 'expected_revision': 0}).encode()
                    request = Request(address + '/api/v1/playlist/rules', data=payload, method='PUT',
                                      headers={'Content-Type': 'application/json', 'Origin': address})
                    with http.open(request, timeout=5) as response:
                        expected = {'repeat': True, 'skip_invalid': False, 'revision': 1}
                        if int(args.new_schema[:4]) >= 30: expected['auto_add_approved'] = False
                        assert json.load(response) == expected
                if args.check_playlist_autofill:
                    http = build_opener(ProxyHandler({}))
                    with http.open(address + '/api/v1/playlist/rules', timeout=5) as response:
                        assert json.load(response) == {'repeat': True, 'skip_invalid': False, 'auto_add_approved': False, 'revision': 1}
                    payload = json.dumps({'repeat': True, 'skip_invalid': False, 'auto_add_approved': True, 'expected_revision': 1}).encode()
                    request = Request(address + '/api/v1/playlist/rules', data=payload, method='PUT',
                                      headers={'Content-Type': 'application/json', 'Origin': address})
                    with http.open(request, timeout=5) as response:
                        assert json.load(response) == {'repeat': True, 'skip_invalid': False, 'auto_add_approved': True, 'revision': 2}
                if args.check_visual_text_layers:
                    http = build_opener(ProxyHandler({}))
                    scene_url = address + '/api/v1/visual/scenes/' + scene_id
                    with http.open(scene_url, timeout=5) as response:
                        scene = json.load(response)
                    assert scene['name'] == 'Původní scéna' and scene['text_layers'] == []
                    payload = json.dumps({'name': 'Původní scéna', 'expected_revision': 1, 'text_layers': [{'content': 'Zkušební titulek'}]}).encode()
                    request = Request(scene_url, data=payload, method='PUT', headers={'Content-Type': 'application/json', 'Origin': address})
                    with http.open(request, timeout=5) as response:
                        scene = json.load(response)
                    assert scene['revision'] == 2 and scene['text_layers'][0]['content'] == 'Zkušební titulek'
                if args.check_agent_scenes:
                    http = build_opener(ProxyHandler({}))
                    with http.open(address + '/api/v1/visual/scenes/' + scene_id + '/history', timeout=5) as response:
                        history = json.load(response)
                    assert len(history) == 1 and history[0]['name'] == 'Původní scéna' and history[0]['origin'] == 'unknown'
                archives = list((data / 'backups').glob('*.zip'))
                assert len(archives) == 1
                with zipfile.ZipFile(archives[0]) as archive:
                    assert json.loads(archive.read('manifest.json'))['schema'] == args.old_schema
                    assert archive.testzip() is None
                with build_opener(ProxyHandler({})).open(address + '/api/v1/backups', timeout=5) as response:
                    backups = json.load(response)['backups']
                assert [item['id'] for item in backups] == [archives[0].stem]
                with build_opener(ProxyHandler({})).open(address + '/api/v1/backups/' + archives[0].stem + '/download', timeout=5) as response:
                    downloaded = response.read()
                assert hashlib.sha256(downloaded).hexdigest() == hashlib.sha256(archives[0].read_bytes()).hexdigest()
                if args.check_live_alert_history:
                    request = Request(address + '/api/v1/backups/' + archives[0].stem + '/restore-local', data=b'', method='POST', headers={'Origin':address})
                    with build_opener(ProxyHandler({})).open(request, timeout=60) as response:
                        restored = json.load(response)
                    restored_path = Path(restored['directory']).resolve(strict=True)
                    assert restored_path.is_relative_to((data / 'restores').resolve(strict=True))
                    with sqlite3.connect(restored_path / 'newsrs.sqlite3') as db:
                        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (args.new_schema,)
                        assert db.execute('SELECT count(*) FROM live_alert_events').fetchone() == (0,)
                        assert db.execute('SELECT title FROM feeds WHERE id=?', (feed_id,)).fetchone() == ('Zkušební zdroj',)
                (test_root / 'stop').touch()
                _, stderr = process.communicate(timeout=45)
                assert process.returncode == 0, stderr
            finally:
                if process.poll() is None:
                    (test_root / 'stop').touch()
                    try:
                        process.wait(timeout=45)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGTERM)
                        process.wait(timeout=10)
            results[kind] = {'decline_preserved_old_version': True, 'confirmed_upgrade': True,
                             'old_backup_available': True, 'backup_listed_and_downloaded': True,
                             'empty_access_history_checked': args.check_access_history,
                             'alert_thresholds_checked': args.check_alert_thresholds,
                             'alert_history_checked': args.check_alert_history,
                             'agent_lyric_provenance_schema_checked': args.check_agent_lyrics,
                             'agent_job_provenance_schema_checked': args.check_agent_jobs,
                             'agent_track_provenance_schema_checked': args.check_agent_tracks,
                             'obs_alert_schema_checked': args.check_obs_alerts,
                             'agent_scene_schema_and_legacy_origin_checked': args.check_agent_scenes,
                             'live_alert_history_and_old_backup_restore_checked': args.check_live_alert_history,
                             'live_alert_history_browser_checked': args.live_alert_browser,
                             'alert_history_browser': alert_browser,
                             'yue_duration_checked': args.check_yue_duration,
                             'synthetic_feed_preserved': True, 'playlist_rules_checked': args.check_playlist_rules,
                             'vst3_derivations_checked': args.check_vst3_derivations,
                             'vst3_publications_checked': args.check_vst3_publications,
                             'visual_text_layers_checked': args.check_visual_text_layers,
                             'vst3_parameters_checked': args.check_vst3_parameters,
                             'vst3_tail_checked': args.check_vst3_tail,
                             'playlist_autofill_checked': args.check_playlist_autofill}
        print(json.dumps({'old_deb_sha256': args.old_sha256, 'new_deb_sha256': args.new_sha256,
                          'flatpak_sha256': args.flatpak_sha256, 'results': results,
                          'fake_dialogs_and_default_browser_launcher': True,
                          'explicit_real_browser_tested': args.alert_history_browser or args.live_alert_browser,
                          'system_installation': False}, indent=2))


if __name__ == '__main__':
    main()
