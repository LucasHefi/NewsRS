"""Exercise the local M3U bridge with VLC and a disposable silent playlist."""
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
if sys.argv[1:] != ['--run-disposable-vlc']:
    raise SystemExit('Expected --run-disposable-vlc.')
if not Path('/usr/bin/vlc').is_file():
    raise SystemExit('VLC is unavailable.')
data = Path(tempfile.mkdtemp(prefix='newsrs-remaining-'))
server = subprocess.Popen([str(ROOT / '.venv/bin/python'), str(ROOT / 'tools/probes/playlist_remaining_server.py'),
                           '--disposable-test-data', str(data)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
player = None
try:
    with selectors.DefaultSelector() as selector:
        selector.register(server.stdout, selectors.EVENT_READ)
        if not selector.select(60): raise RuntimeError('Fixture did not start.')
        config = json.loads(server.stdout.readline())
    origin = config['url']
    if not origin.startswith('http://127.0.0.1:'): raise RuntimeError('Unexpected fixture address.')
    def read(path):
        with urlopen(origin + path, timeout=5) as response: return json.load(response)
    playlist = read('/api/v1/playlist')
    try:
        with urlopen(origin + '/api/v1/playlist/local.m3u', timeout=5): pass
        raise AssertionError('A playlist with a missing file must not be exported.')
    except HTTPError as error:
        if error.code != 409: raise
    missing = playlist['entries'][1]
    request = Request(origin + '/api/v1/playlist/entries/' + missing['id'] + '/remove',
                      data=json.dumps({'expected_revision':playlist['revision']}).encode(), headers={'Content-Type':'application/json'})
    with urlopen(request, timeout=5) as response: playlist = json.load(response)
    entries = [entry['id'] for entry in playlist['entries']]
    if len(entries) != 2 or read('/api/v1/playback/lease/current') != {'reported':None}: raise AssertionError('Unexpected initial state.')
    env = {**os.environ, 'HOME':str(data), 'XDG_CONFIG_HOME':str(data/'config'), 'XDG_CACHE_HOME':str(data/'cache'),
           'XDG_DATA_HOME':str(data/'local'), 'DISPLAY':'', 'WAYLAND_DISPLAY':'', 'PULSE_SERVER':'unix:/nonexistent'}
    log = data / 'vlc.log'
    with log.open('w+') as output:
        player = subprocess.Popen(['/usr/bin/vlc','--intf','dummy','--aout','dummy','--no-video','--ignore-config',
                                   '--no-media-library','--play-and-exit','-vv',origin+'/api/v1/playlist/local.m3u'],
                                  env=env, stdout=output, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            output.flush(); content = log.read_text(errors='replace')
            if 'GET /api/v1/playlist/entries/' + entries[0] + '/audio HTTP/' in content: break
            if player.poll() is not None: raise RuntimeError('VLC stopped before opening the first track.')
            time.sleep(.1)
        else: raise RuntimeError('VLC did not request the first track.')
        if read('/api/v1/playback/lease/current') != {'reported':None}: raise AssertionError('External playback incorrectly reported a local player.')
        browser = subprocess.run(['/usr/bin/node',str(ROOT/'tools/probes/playlist_external_browser.cjs'),origin,'/usr/bin/google-chrome'],
                                 env=env,text=True,capture_output=True,timeout=20)
        if browser.returncode: raise RuntimeError('Browser verification failed: '+browser.stderr[-1200:])
        browser_result=json.loads(browser.stdout.splitlines()[-1])
        if not browser_result.get('external_position_unknown') or player.poll() is not None:
            raise AssertionError('External playback was not active during UI verification.')
        if player.wait(timeout=70) != 0: raise RuntimeError('VLC failed.')
        output.flush(); content = log.read_text(errors='replace')
    markers = ["/api/v1/playlist/entries/" + entry + "/audio' successfully opened" for entry in entries]
    positions = [content.find(marker) for marker in markers]
    if min(positions) < 0 or positions != sorted(positions): raise AssertionError('VLC did not open both tracks in order.')
    if content.count('EOF reached') < 3 or 'end of playlist, exiting' not in content or 'using audio output module "adummy"' not in content:
        raise AssertionError('VLC did not finish the silent playlist.')
    if read('/api/v1/playback/lease/current') != {'reported':None}: raise AssertionError('External playback altered local reporting.')
    version = subprocess.run(['/usr/bin/vlc','--version'], env=env, text=True, capture_output=True, check=True, timeout=5).stdout.splitlines()[0]
    print(json.dumps({'ok':True,'vlc_version':version,'synthetic_silent_tracks':2,'missing_file_rejected':True,
                      'external_local_m3u_opened_in_order':True,'dummy_audio_output':True,'completed_playlist':True,
                      'local_player_reported_none_during_and_after':True,'browser_unknown_during_vlc':True,
                      'browser_viewport_width':browser_result['viewport_width'],'production_delivery_tested':False}))
finally:
    if player is not None and player.poll() is None:
        player.terminate(); player.wait(timeout=10)
    server.terminate();server.wait(timeout=10)
    shutil.rmtree(data)
