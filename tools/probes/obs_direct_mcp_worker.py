"""Worker for the private-network real OBS direct MCP probe."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

if len(sys.argv) != 2 or os.environ.get('HOME') != '/work/home' or Path('/home/jolanda').exists() or Path('/dev/snd').exists():
    raise SystemExit('Unsafe isolation')
with socket.socket() as probe:
    probe.settimeout(.5)
    if probe.connect_ex(('127.0.0.1', int(sys.argv[1]))) == 0:
        raise SystemExit('Host network accessible')
sys.path[:0] = ['/work/backend', '/work/packages']
from mcp import Client
from mcp.client.stdio import StdioServerParameters

def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]

home = Path('/work/home')
port, agent_port = free_port(), free_port()
secret = secrets.token_urlsafe(32)
token = secrets.token_urlsafe(32)
cfg = home/'.config/obs-studio/plugin_config/obs-websocket/config.json'
cfg.parent.mkdir(parents=True)
cfg.write_text(json.dumps({'first_load': False, 'server_enabled': True, 'server_port': port,
                           'auth_required': True, 'server_password': secret, 'alerts_enabled': False}))
(home/'.config/obs-studio/user.ini').write_text('[General]\nFirstRun=true\n')
Path('/tmp/.X11-unix').mkdir(mode=0o1777, exist_ok=True)
processes = []
try:
    x = subprocess.Popen(['/usr/bin/Xvfb', ':97', '-screen', '0', '1280x720x24', '-nolisten', 'tcp'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); processes.append(x)
    for _ in range(100):
        if Path('/tmp/.X11-unix/X97').exists(): break
        if x.poll() is not None: raise RuntimeError('X server stopped')
        time.sleep(.05)
    else: raise RuntimeError('X server unavailable')
    env = {**os.environ, 'DISPLAY': ':97', 'XDG_CONFIG_HOME': str(home/'.config'),
           'XDG_DATA_HOME': str(home/'.local/share'), 'XDG_CACHE_HOME': str(home/'.cache'),
           'QT_QPA_PLATFORM': 'xcb', 'XDG_SESSION_TYPE': 'x11', 'NO_AT_BRIDGE': '1',
           'ALSA_CONFIG_PATH': '/dev/null', 'PULSE_SERVER': 'unix:/work/no-pulse'}
    obs = subprocess.Popen(['/usr/bin/obs', '--multi', '--disable-updater', '--disable-missing-files-check'],
                           env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    processes.append(obs)
    for _ in range(300):
        if obs.poll() is not None: raise RuntimeError('OBS stopped')
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=.1): break
        except OSError: time.sleep(.1)
    else: raise RuntimeError('OBS websocket unavailable')
    agent_env = {**env, 'PYTHONPATH': '/work/backend:/work/packages', 'NEWSRS_DATA_DIR': '/work/home/data',
                 'NEWSRS_AGENT_OBS_DIRECT_STATUS_TOKEN': token}
    agent = subprocess.Popen(['/usr/bin/python3', '-m', 'uvicorn', 'newsrs.agent_audio_api:app',
                              '--host', '127.0.0.1', '--port', str(agent_port), '--no-access-log'],
                             env=agent_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); processes.append(agent)
    for _ in range(200):
        if agent.poll() is not None: raise RuntimeError('Agent stopped')
        try:
            with socket.create_connection(('127.0.0.1', agent_port), timeout=.1): break
        except OSError: time.sleep(.1)
    else: raise RuntimeError('Agent unavailable')
    params = StdioServerParameters(command='/usr/bin/python3', args=['-m', 'newsrs.mcp_audio_server'], cwd='/work/backend',
              env={'PATH': '/usr/bin', 'PYTHONPATH': '/work/backend:/work/packages', 'NEWSRS_AGENT_AUDIO_PORT': str(agent_port),
                   'NEWSRS_AGENT_OBS_DIRECT_STATUS_TOKEN': token, 'NEWSRS_MCP_ALLOWED_SCOPES': 'OBS_DIRECT_STATUS'})
    async def exercise():
        async with Client(params) as client:
            for _ in range(40):
                result = await client.call_tool('check_obs_direct', {'port': port, 'password': secret})
                if not result.is_error and result.structured_content['state'] == 'observed': break
                await asyncio.sleep(.25)
            else: raise RuntimeError('OBS snapshot unavailable')
            data = result.structured_content
            assert data['source'] == 'local_obs_direct' and data['obs']['port'] == port
            assert data['obs']['obs_version'] and data['obs']['scenes'] and not data['obs']['active']
            bad = await client.call_tool('check_obs_direct', {'port': port, 'password': 'incorrect'})
            assert not bad.is_error and bad.structured_content['reason'] == 'authentication'
            print(json.dumps({'ok': True, 'real_obs': True, 'obs_version': data['obs']['obs_version'],
                              'real_stdio_mcp': True, 'private_network': True, 'wrong_password': True,
                              'stream_active': data['obs']['active']}), flush=True)
    asyncio.run(exercise())
finally:
    for process in reversed(processes):
        if process.poll() is None: process.terminate()
    for process in reversed(processes):
        try: process.wait(timeout=10)
        except subprocess.TimeoutExpired: process.kill(); process.wait()
