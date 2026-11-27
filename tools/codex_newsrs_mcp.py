#!/usr/bin/env python3
"""Launch a private NewsRS agent service for one Codex MCP connection."""
import os
from pathlib import Path
import secrets
import select
import signal
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
sys.path.insert(0, str(BACKEND))

# Deliberately limited; additions require matching tokens in both processes.
SCOPES = ('WORKFLOW', 'NEWS', 'NEWS_WRITE', 'FEED_REFRESH', 'LYRICS', 'LYRICS_WRITE',
          'LYRICS_REVIEW', 'LYRICS_APPROVE', 'JOBS', 'JOBS_WRITE', 'MODELS_READ',
          'TRACKS', 'TRACKS_REVIEW', 'TRACKS_WRITE', 'PLAYLIST', 'PLAYLIST_WRITE',
          'PLAYBACK_READ', 'LOCAL_CONTROL', 'MUSIC_START_READ', 'MUSIC_START')


def main():
    from newsrs.db import default_database_path
    from newsrs.local_ui import check_database
    from newsrs.running_dataset import running_dataset

    base = default_database_path().parent
    active = running_dataset(base)
    if active is None:
        raise RuntimeError('Nelze ověřit aktivní datovou sadu; spusťte místní NewsRS.')
    database = active / 'newsrs.sqlite3'
    if not database.is_file():
        raise RuntimeError('Databáze NewsRS neexistuje; nejprve spusťte aplikaci.')
    check_database(database)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('NEWSRS_AGENT_') and k != 'NEWSRS_MCP_ALLOWED_SCOPES'}
    env['PYTHONPATH'] = str(BACKEND)
    env['NEWSRS_DATA_DIR'] = str(active)
    env['NEWSRS_MCP_ALLOWED_SCOPES'] = ','.join(SCOPES)
    for scope in SCOPES:
        env[f'NEWSRS_AGENT_{scope}_TOKEN'] = secrets.token_urlsafe(32)

    agent = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'],
                             cwd=BACKEND, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=sys.stderr, text=True)
    bridge = None
    try:
        ready, _, _ = select.select([agent.stdout], [], [], 20)
        if not ready:
            raise RuntimeError('Agentní služba se včas nespustila.')
        socket_path = agent.stdout.readline().strip()
        if not socket_path or agent.poll() is not None:
            raise RuntimeError('Agentní služba nevytvořila soukromý socket.')
        env['NEWSRS_AGENT_SOCKET'] = socket_path
        bridge = subprocess.Popen([sys.executable, '-m', 'newsrs.mcp_audio_server'],
                                  cwd=BACKEND, env=env)
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda signum, _frame: bridge.send_signal(signum) if bridge.poll() is None else None)
        return bridge.wait()
    finally:
        if bridge is not None and bridge.poll() is None:
            bridge.terminate()
            try:
                bridge.wait(timeout=5)
            except subprocess.TimeoutExpired:
                bridge.kill()
                bridge.wait()
        if agent.poll() is None:
            agent.terminate()
            try:
                agent.wait(timeout=5)
            except subprocess.TimeoutExpired:
                agent.kill()
                agent.wait()
        if agent.stdout is not None:
            agent.stdout.close()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(f'NewsRS MCP nelze spustit: {error}', file=sys.stderr)
        sys.exit(1)
