"""User-controlled local lifecycle for the experimental HLS audio bridge."""
import ipaddress
import json
import os
from pathlib import Path
import queue
import select
import shutil
import subprocess
import sys
import threading

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from newsrs.db import default_database_path

router = APIRouter(prefix='/api/v1/obs/hls-bridge', tags=['obs'])


class StartInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    allow_local_clients: bool
    ffmpeg_path: str | None = Field(default=None, min_length=1, max_length=4096)


def local_only(request: Request):
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else '')
    except ValueError:
        peer = None
    forwarded = any(key.lower() == 'forwarded' or key.lower().startswith('x-forwarded-') for key in request.headers)
    if peer is None or not peer.is_loopback or forwarded:
        raise HTTPException(403, 'Ovládání mostu je dostupné jen na tomto počítači.')


def find_ffmpeg(requested: str | None) -> Path:
    if requested:
        path = Path(requested)
        if not path.is_absolute() or '\0' in requested:
            raise HTTPException(422, 'Zadejte úplnou cestu k programu FFmpeg.')
    else:
        candidate = shutil.which('ffmpeg')
        if not candidate:
            raise HTTPException(409, 'FFmpeg nebyl nalezen. Nainstalujte jej nebo zadejte jeho úplnou cestu.')
        path = Path(candidate)
    try:
        path = path.resolve(strict=True)
        if not path.is_file() or not os.access(path, os.X_OK):
            raise OSError('not executable')
        result = subprocess.run([str(path), '-version'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=5, close_fds=True, check=False)
        if result.returncode != 0:
            raise OSError('version failed')
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        raise HTTPException(409, 'FFmpeg se nepodařilo spustit. Zkontrolujte jeho instalaci a cestu.') from None
    return path


class HlsManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._process = None
        self._port = None
        self._launcher = None
        self._launch_queue = None

    def _launch(self, command, env):
        # PR_SET_PDEATHSIG tracks the creating Linux thread. Keep this one
        # alive across requests, rather than spawning from a request worker.
        if self._launcher is None or not self._launcher.is_alive():
            self._launch_queue = queue.Queue()
            def run():
                while True:
                    item = self._launch_queue.get()
                    if item is None: return
                    args, variables, response = item
                    try:
                        result = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                  stderr=subprocess.DEVNULL, env=variables, close_fds=True)
                        response.put((result, None))
                    except Exception as error:
                        response.put((None, error))
            self._launcher = threading.Thread(target=run, daemon=True, name='newsrs-hls-launcher')
            self._launcher.start()
        result = queue.Queue(maxsize=1)
        self._launch_queue.put((command, env, result))
        process, error = result.get()
        if error is not None:
            raise error
        return process

    def _status(self):
        if self._process is not None and self._process.poll() is not None:
            self._process.wait()
            if self._process.stdout: self._process.stdout.close()
            self._process = None; self._port = None
        return {'status': 'running' if self._process is not None else 'stopped', 'port': self._port}

    def status(self):
        with self._lock:
            return self._status()

    def start(self, ffmpeg_path: str | None):
        if not sys.platform.startswith('linux'):
            raise HTTPException(409, 'Automatické spuštění mostu je zatím dostupné pouze na Linuxu.')
        with self._lock:
            if self._status()['status'] == 'running':
                return self._status()
            executable = find_ffmpeg(ffmpeg_path)
            try:
                root = default_database_path().parent.resolve(strict=True)
                env = os.environ.copy()
                for key in tuple(env):
                    if key.startswith('NEWSRS_AGENT_'):
                        env.pop(key)
                env['NEWSRS_DATA_DIR'] = str(root)
                backend = str(Path(__file__).resolve().parents[1])
                env['PYTHONPATH'] = backend + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
                process = self._launch([sys.executable, '-m', 'newsrs.hls_supervisor', '--parent-pid', str(os.getpid()),
                                        '--ffmpeg', str(executable)], env)
                ready, _, _ = select.select([process.stdout], [], [], 15)
                raw = process.stdout.readline(1025) if ready else b''
                value = json.loads(raw) if raw and len(raw) <= 1024 else {}
                if not isinstance(value, dict): value = {}
                if value.get('status') == 'busy':
                    self._stop_process(process)
                    raise HTTPException(409, 'Pro tuto datovou složku už běží jiný HLS most.')
                port = value.get('port')
                if value.get('status') != 'running' or type(port) is not int or not 1 <= port <= 65535 or process.poll() is not None:
                    self._stop_process(process)
                    raise HTTPException(503, 'HLS most se nepodařilo spustit. Ověřte databázi a FFmpeg.')
                self._process, self._port = process, port
                return self._status()
            except HTTPException:
                raise
            except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
                if 'process' in locals():
                    self._stop_process(process)
                raise HTTPException(503, 'HLS most se nepodařilo spustit. Ověřte databázi a FFmpeg.') from None

    @staticmethod
    def _stop_process(process):
        if process.poll() is None:
            try: process.terminate()
            except ProcessLookupError: pass
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=4)
        if process.stdout:
            process.stdout.close()

    def stop(self):
        with self._lock:
            process = self._process
            self._process = None; self._port = None
            if process is not None:
                self._stop_process(process)
            return self._status()

    def close(self):
        with self._lock:
            self.stop()
            if self._launcher is not None:
                self._launch_queue.put(None)
                self._launcher.join(timeout=5)
                self._launcher = None; self._launch_queue = None


manager = HlsManager()


@router.get('')
def bridge_status(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.status()


@router.post('/start')
def start_bridge(data: StartInput, request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    if data.allow_local_clients is not True:
        raise HTTPException(422, 'Spuštění vyžaduje povolení místního přístupu ke schválenému zvuku.')
    return manager.start(data.ffmpeg_path)


@router.post('/stop')
def stop_bridge(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.stop()
