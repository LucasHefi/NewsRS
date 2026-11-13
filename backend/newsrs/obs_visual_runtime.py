"""Explicit, local lifecycle for one presentation-only visual bridge."""
import json
import os
import re
import secrets
from pathlib import Path
import select
import subprocess
import sys
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.obs_hls_runtime import HlsManager, local_only
from newsrs.visual_media import _scene

router = APIRouter(prefix='/api/v1/obs/visual-bridge', tags=['obs'])


def visual_assets_dir() -> Path:
    """Find assets beside this installation, including an extracted package."""
    python_dir = Path(__file__).resolve().parent.parent
    if python_dir.name == 'python' and python_dir.parent.name == 'newsrs-prototype':
        return python_dir.parents[2] / 'share/newsrs-prototype/visual'
    if python_dir.name == 'python' and python_dir.parent.name == 'newsrs':
        return python_dir.parents[2] / 'share/newsrs/visual'
    return Path(__file__).resolve().parents[2] / 'frontend/visual-dist'


class StartInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    scene_id: str = Field(min_length=36, max_length=36)
    allow_local_clients: bool
    allow_current: bool = False


class VisualManager(HlsManager):
    # The HLS manager supplies the long-lived launcher thread and bounded child
    # cleanup; the visual supervisor and its lock are independent of audio.
    def __init__(self):
        super().__init__()
        self._scene_id = None
        self._allow_current = None

    def _status(self):
        state = super()._status()
        if state['status'] == 'stopped':
            self._scene_id = None; self._allow_current = None
        return {**state, 'scene_id': self._scene_id, 'allow_current': self._allow_current}

    def agent_apply_if_current(self, *, epoch, dataset_tag, action, deadline, session=None,
                               start=None, expected_scene_revision=None):
        """Internal compare-and-apply only; caller must provide permission, review and a durable outcome."""
        if (not isinstance(epoch, str) or re.fullmatch(r'[0-9a-f]{32}', epoch) is None
                or not isinstance(dataset_tag, str) or re.fullmatch(r'[0-9a-f]{64}', dataset_tag) is None
                or type(deadline) not in (int, float) or not 0 < deadline < float('inf')):
            raise HTTPException(422, 'Neplatné podklady příkazu obrazového mostu.')
        with self._lock:
            if time.time() >= deadline:
                raise HTTPException(409, 'Platnost příkazu vypršela.')
            current = self.agent_context()
            if not secrets.compare_digest(epoch, current['epoch']) or not secrets.compare_digest(dataset_tag, current['dataset_tag']):
                raise HTTPException(409, 'Obrazový most nebo datová složka se změnily.')
            if action == 'stop':
                if start is not None or expected_scene_revision is not None or current['status'] != 'running':
                    raise HTTPException(409, 'Obrazový most nelze za těchto podmínek zastavit.')
                return self.stop()
            if action != 'start':
                raise HTTPException(422, 'Neznámá akce obrazového mostu.')
            if (current['status'] != 'stopped' or not isinstance(start, StartInput) or not start.allow_local_clients
                    or type(expected_scene_revision) is not int or expected_scene_revision < 1 or not isinstance(session, Session)):
                raise HTTPException(409, 'Obrazový most nelze za těchto podmínek spustit.')
            try:
                session.execute(text('BEGIN IMMEDIATE'))
                database = session.execute(text('PRAGMA database_list')).mappings().all()
                main = next(row['file'] for row in database if row['name'] == 'main')
                if not main or not os.path.samefile(main, default_database_path()):
                    raise HTTPException(409, 'Datová složka scény se změnila.')
                if _scene(session, start.scene_id)['revision'] != expected_scene_revision:
                    raise HTTPException(409, 'Scéna se mezitím změnila.')
                if time.time() >= deadline or not secrets.compare_digest(dataset_tag, self.agent_context()['dataset_tag']):
                    raise HTTPException(409, 'Platnost příkazu nebo datová složka se změnily.')
                result = self.start(start.scene_id, start.allow_current)
                session.commit()
                return result
            except BaseException:
                session.rollback()
                raise

    def start(self, scene_id: str, allow_current: bool):
        if not sys.platform.startswith('linux'):
            raise HTTPException(409, 'Automatické spuštění obrazového mostu je zatím dostupné pouze na Linuxu.')
        with self._lock:
            status = self._status()
            if status['status'] == 'running':
                if status['scene_id'] == scene_id and status['allow_current'] == allow_current:
                    return status
                raise HTTPException(409, 'Obrazový most už běží s jinou scénou nebo nastavením. Nejprve ho ukončete.')
            try:
                root = default_database_path().parent.resolve(strict=True)
                dist = visual_assets_dir().resolve(strict=True)
                env = os.environ.copy()
                for key in tuple(env):
                    if key.startswith('NEWSRS_AGENT_'):
                        env.pop(key)
                env['NEWSRS_DATA_DIR'] = str(root)
                backend = str(Path(__file__).resolve().parents[1])
                env['PYTHONPATH'] = backend + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
                command = [sys.executable, '-m', 'newsrs.visual_supervisor', '--parent-pid', str(os.getpid()),
                           '--scene-id', scene_id, '--dist', str(dist)]
                if allow_current:
                    command.append('--allow-current')
                process = self._launch(command, env)
                ready, _, _ = select.select([process.stdout], [], [], 15)
                raw = process.stdout.readline(1025) if ready else b''
                value = json.loads(raw) if raw and len(raw) <= 1024 else {}
                if not isinstance(value, dict): value = {}
                if value.get('status') == 'busy':
                    self._stop_process(process)
                    raise HTTPException(409, 'Pro tuto datovou složku už běží jiný obrazový most.')
                port = value.get('port')
                if value.get('status') != 'running' or type(port) is not int or not 1 <= port <= 65535 or process.poll() is not None:
                    self._stop_process(process)
                    raise HTTPException(503, 'Obrazový most se nepodařilo spustit. Ověřte obrazový výstup a databázi.')
                self._process, self._port = process, port
                self._scene_id, self._allow_current = scene_id, allow_current
                return self._status()
            except HTTPException:
                raise
            except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
                if 'process' in locals():
                    self._stop_process(process)
                raise HTTPException(503, 'Obrazový most se nepodařilo spustit. Ověřte obrazový výstup a databázi.') from None


manager = VisualManager()


@router.get('')
def bridge_status(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.status()


@router.get('/agent-context')
def bridge_agent_context(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    context = manager.agent_context()
    context.pop('effect_enabled')
    return context


@router.post('/start')
def start_bridge(data: StartInput, request: Request, response: Response, session: Session = Depends(session_for_request)):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    if not data.allow_local_clients:
        raise HTTPException(422, 'Spuštění vyžaduje povolení místního přístupu k vybrané scéně a jejím médiím.')
    _scene(session, data.scene_id)
    return manager.start(data.scene_id, data.allow_current)


@router.post('/stop')
def stop_bridge(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.stop()
