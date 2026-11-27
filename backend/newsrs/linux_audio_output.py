"""Machine-local selection and playback on explicit audio outputs."""
from contextlib import contextmanager
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
from threading import Lock
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.app_lock import desktop_lock
from newsrs.feeds import session_for_request
from newsrs.local_ui_error import LocalUIError

from newsrs.linux_audio_devices import SINK_ID, VIRTUAL_ID, VIRTUAL_LABEL, _ensure_virtual, _own_virtual, _usable
from newsrs.linux_pulse import Connection, PCM_RATE, PulseError, PulseUnavailable
from newsrs.windows_audio_output import CABLE_OWNER


# Preserve the existing route for the shipped frontend and API clients.
router = APIRouter(prefix='/api/v1/linux-audio-output')
ENDPOINT_ID = r'[^\x00-\x20\x7f]{1,255}'
mutation = Lock()


def _flatpak() -> bool:
    return Path('/.flatpak-info').exists()


def _supported() -> bool:
    return sys.platform == 'win32' or sys.platform.startswith('linux')


def _machine_config() -> Path:
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / (
            'NewsRS-prototype/audio-output/windows-audio-output.json'
        )
    root = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return root / 'newsrs' / 'linux-audio-output.json'


def _runtime() -> Path:
    return Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')


def _load_selection() -> str | None:
    try:
        with _machine_config().open(encoding='utf-8') as file:
            data = json.loads(file.read(4097))
        selected = data['selected']
        pattern = ENDPOINT_ID if sys.platform == 'win32' else SINK_ID
        if selected is not None and (not isinstance(selected, str) or not re.fullmatch(pattern, selected)):
            raise ValueError
        return selected
    except FileNotFoundError:
        return None
    except (ValueError, OSError, KeyError, TypeError) as error:
        raise PulseError('Uloženou volbu zvukového výstupu nelze načíst.') from error


def _save_selection(selected: str | None) -> None:
    _save_config(_machine_config(), {'selected': selected})


def _save_config(path: Path, data: dict) -> None:
    temporary = None
    try:
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(data, file)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    except OSError as error:
        raise PulseError('Volbu výstupu nelze uložit pro tento počítač.') from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def _pulse():
    if _flatpak():
        from newsrs.linux_audio_bridge import Bridge

        with Bridge(_runtime()) as connection:
            yield connection
        return
    with Connection(_runtime() / 'pulse' / 'native') as connection:
        if 'PipeWire' not in connection.server()[0]:
            raise PulseUnavailable('Místní zvuková služba není PipeWire-Pulse.')
        yield connection


@contextmanager
def _output_connection():
    if sys.platform == 'win32':
        from newsrs.windows_audio_output import Connection as WindowsConnection

        with WindowsConnection().open() as connection:
            yield connection
    else:
        with _pulse() as connection:
            yield connection


def _windows_status(sinks, selected):
    cable = [sink for sink in sinks if sink.owner == CABLE_OWNER and sink.monitor]
    obs = cable[0] if len(cable) == 1 else None
    choices = [
        {'id': sink.name, 'label': sink.label, 'kind': 'obs' if sink.owner == CABLE_OWNER
         else 'physical' if sink.hardware else 'virtual'}
        for sink in sinks if re.fullmatch(ENDPOINT_ID, sink.name)
    ]
    choices.sort(key=lambda device: (device['kind'] != 'physical', device['label'].casefold(), device['id']))
    return {
        'platform': 'windows', 'state': 'missing' if selected and all(d['id'] != selected for d in choices) else 'ready',
        'selected': selected, 'devices': choices, 'virtual': 'ready' if obs else 'absent',
        'obs_source': obs.monitor if obs else None, 'obs_output': obs.name if obs else None,
    }


def _status(pulse, selected):
    sinks = pulse.sinks()
    if sys.platform == 'win32':
        return _windows_status(sinks, selected)
    options = [
        {'id': sink.name, 'label': VIRTUAL_LABEL if _own_virtual(sink) else sink.label or sink.name,
         'kind': 'obs' if _own_virtual(sink) else 'physical' if sink.hardware else 'virtual'}
        for sink in sinks if _usable(sink)
    ]
    options.sort(key=lambda device: (device['kind'] != 'physical', device['label'].casefold(), device['id']))
    virtual = next((sink for sink in sinks if sink.name == VIRTUAL_ID), None)
    return {
        'state': 'missing' if selected is not None and all(device['id'] != selected for device in options) else 'ready',
        'selected': selected, 'devices': options,
        'virtual': 'absent' if virtual is None else 'ready' if _own_virtual(virtual) else 'conflict',
        'obs_source': virtual.monitor if virtual is not None and _own_virtual(virtual) else None,
    }


@contextmanager
def _configuration_lock():
    if sys.platform == 'win32':
        config = _machine_config()
        try:
            config.parent.mkdir(parents=True, exist_ok=True)
            with mutation, desktop_lock(config):
                yield
        except (OSError, LocalUIError) as error:
            raise PulseUnavailable('Nastavení zvuku Windows je nedostupné nebo ho mění jiný NewsRS.') from error
        return
    # Serialize module creation across all NewsRS processes in this user session.
    import fcntl

    with mutation:
        try:
            runtime = _runtime()
            if _flatpak():
                runtime /= 'app/io.github.LucasHefi.NewsRS'
            lock = os.open(runtime / 'newsrs-audio-output.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except OSError as error:
            raise PulseUnavailable('Místní zvuková relace není dostupná.') from error
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise PulseError('Jiná instance NewsRS právě nastavuje výstup. Zkuste akci znovu.') from error
            yield
        finally:
            os.close(lock)


@contextmanager
def open_selected_output(*, expected: str | None = None):
    """Open the machine's saved sink for stereo s16le / 48 kHz PCM."""
    selected = _load_selection()
    if selected is None:
        raise PulseError('Nejdřív vyberte hlavní zvukový výstup.')
    if expected is not None and selected != expected:
        raise PulseError('Volba hlavního výstupu se změnila. Zastavte a znovu spusťte playlist.')
    with _output_connection() as pulse:
        windows = sys.platform == 'win32'
        sink = next((item for item in pulse.sinks()
                     if item.name == selected and (windows or _usable(item))), None)
        if sink is None:
            raise PulseError('Uložený výstup je nedostupný. Připojte zařízení nebo vyberte jiné.')
        with pulse.playback(sink) as output:
            yield output


@lru_cache(maxsize=1)
def _test_signal() -> bytes:
    # A quiet 400 ms stereo tone with a 20 ms fade at each end.
    length = PCM_RATE * 2 // 5
    fade = PCM_RATE // 50
    return b''.join(
        struct.pack('<hh', *(round(1800 * min(1.0, i / fade, (length - 1 - i) / fade)
                                  * math.sin(math.tau * hz * i / PCM_RATE)) for hz in (500, 800)))
        for i in range(length)
    )


def _available_here(request: Request) -> bool:
    peer = request.client.host if request.client else ''
    forwarded = any(key == 'forwarded' or key.startswith('x-forwarded-') for key in request.headers)
    return (_supported() and peer in {'127.0.0.1', '::1'} and not forwarded
            and getattr(request.app.state, 'access_control', None) is None)


@contextmanager
def _local_change(request):
    if not _available_here(request):
        raise HTTPException(403, 'Zvukový výstup lze nastavit jen v místní relaci na podporovaném systému.')
    try:
        with _configuration_lock():
            yield
    except PulseUnavailable as error:
        raise HTTPException(503, str(error)) from error
    except PulseError as error:
        raise HTTPException(409, str(error)) from error


def _playback_status(session: Session):
    from newsrs.linux_playlist_output import output_activity
    from newsrs.playback_lease import _lease

    lease = _lease(session)
    locked = bool(lease and lease['expires_unix'] > time.time())
    session.rollback()
    return {'locked': locked, 'native': output_activity(lease) if locked else None}


@router.get('')
def status(request: Request, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    if not _available_here(request):
        return {'state': 'unsupported'}
    selected = None
    playback = _playback_status(session)
    try:
        selected = _load_selection()
        with _output_connection() as pulse:
            return {**_status(pulse, selected), 'playback': playback}
    except PulseError as error:
        unavailable = {'state': 'unavailable', 'selected': selected, 'message': str(error), 'playback': playback}
        if sys.platform == 'win32':
            unavailable['platform'] = 'windows'
        return unavailable


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    selected: str | None = Field(pattern=f'^{ENDPOINT_ID}$')


@contextmanager
def _playlist_idle(session: Session):
    from newsrs.playback_lease import _lease

    # Keep a new lease from starting between the idle check and the action.
    session.execute(text('BEGIN IMMEDIATE'))
    try:
        lease = _lease(session)
        if lease and lease['expires_unix'] > time.time():
            raise PulseError('Nejdřív zastavte playlist nebo průběžný zvukový tok.')
        yield
    finally:
        session.rollback()


@router.put('')
def select(request: Request, selection: Selection, session: Session = Depends(session_for_request)):
    with _local_change(request), _output_connection() as pulse:
        result = _status(pulse, selection.selected)
        if result['state'] == 'missing':
            raise PulseError('Zvolený výstup už není dostupný.')
        from newsrs.playlist_preview import stop_for_device_change
        with _playlist_idle(session):
            stop_for_device_change()
            _save_selection(selection.selected)
        return {**result, 'playback': {'locked': False, 'native': None}}


@router.post('/virtual')
def provision(request: Request, session: Session = Depends(session_for_request)):
    with _local_change(request):
        if sys.platform == 'win32':
            raise HTTPException(409, 'VB-CABLE se instaluje samostatně ve Windows.')
        return _provision_linux(session)


def _provision_linux(session):
    with _pulse() as pulse:
        selected = _load_selection()
        if _flatpak():
            pulse.provision()
        else:
            _ensure_virtual(pulse)
        return {**_status(pulse, selected), 'playback': _playback_status(session)}


@router.post('/verify')
def verify(request: Request, selection: Selection, session: Session = Depends(session_for_request)):
    with _local_change(request), _playlist_idle(session), open_selected_output(expected=selection.selected) as output:
        if output.sink.name != selection.selected:
            raise PulseError('Volba výstupu se změnila. Obnovte seznam a zkuste to znovu.')
        output.write(_test_signal())
        output.drain()
        return {'device': output.sink.name, 'duration_ms': 400}
