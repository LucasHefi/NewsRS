"""Explicit, local lifecycle for one presentation-only visual bridge."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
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
