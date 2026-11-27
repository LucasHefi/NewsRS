"""A separate local transport for auditioning one approved playlist entry."""
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock, Thread
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.linux_audio_monitor import _render, monitor, monitor_target
from newsrs.linux_audio_output import _available_here, _load_selection, _local_change, _output_connection, _status
from newsrs.linux_playlist_output import TrackInvalid, TrackRun, output_activity
from newsrs.linux_pulse import PulseError
from newsrs.models import MusicArtifact, PlaylistEntry
from newsrs.playback_lease import _lease, _playable

router = APIRouter(prefix='/api/v1/linux-audio-output/preview')


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    entry_id: str = Field(pattern=r'^[a-f0-9-]{36}$')
    position: float = Field(default=0, ge=0, le=604800, allow_inf_nan=False)


class PreviewVolume(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    entry_id: str = Field(pattern=r'^[a-f0-9-]{36}$')
    volume: int = Field(ge=0, le=100)


@dataclass
class PreviewRun(TrackRun):
    main: str = ''
    selected: str = ''
    volume: int = 70

    def _artifact(self, session):
        if _load_selection() != self.main or monitor.view()['selected'] != self.selected:
            raise PulseError('Zařízení odposlechu se změnilo.')
        lease = _lease(session)
        if lease and lease['expires_unix'] > time.time():
            native = output_activity(lease)
            if not native or native['device'] != self.main:
                raise PulseError('Hlavní přehrávač nepoužívá ověřený samostatný výstup.')
        entry = session.get(PlaylistEntry, self.spec.entry_id)
        if not _playable(session, entry):
            raise TrackInvalid('Skladba již není dostupná pro odposlech.')
        return session.get(MusicArtifact, entry.artifact_id)

    @contextmanager
    def _route(self):
        with monitor.preview(), _output_connection() as pulse:
            status = _status(pulse, self.main)
            if status['state'] != 'ready' or not any(
                item['id'] == self.selected and item['kind'] == 'physical' for item in status['devices']
            ):
                raise PulseError('Připojte samostatné zařízení odposlechu.')
            sink = monitor_target(pulse.sinks(), self.selected, self.main)
            with pulse.playback(sink, monitoring=True) as output:
                gain = 0.
                def write(pcm):
                    nonlocal gain
                    with self.guard:
                        target = self.volume / 100
                    output.write(_render(pcm, gain, target, 0))
                    gain = target
                yield output, write


_guard = Lock()
_run: PreviewRun | None = None


def _view():
    if not _run:
        return {'phase': 'stopped', 'entry_id': None, 'position': 0, 'duration': None, 'message': ''}
    return {**_run.state(), 'entry_id': _run.spec.entry_id, 'volume': _run.volume}


def _stop():
    if _run and not _run.done.is_set():
        _run.cancel.set()
        if not _run.done.wait(3):
            raise PulseError('Odposlech se ještě zastavuje.')


def stop_for_device_change():
    with _guard:
        _stop()


@router.get('')
def status(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    with _guard:
        return _view() if _available_here(request) else {'phase': 'unsupported'}


@router.post('/start')
def start(data: PreviewRequest, request: Request, session: Session = Depends(session_for_request)):
    global _run
    with _local_change(request), _guard:
        settings = monitor.view()
        main, selected = _load_selection(), settings['selected']
        if not main or not selected or main == selected:
            raise PulseError('Vyberte dvě různá zvuková zařízení.')
        volume = _run.volume if _run and not _run.done.is_set() else settings['volume']
        run = PreviewRun(data, default_database_path(), position=data.position, main=main, selected=selected, volume=volume)
        try:
            run._artifact(session)
        except TrackInvalid as error:
            raise HTTPException(409, str(error)) from error
        finally:
            session.rollback()
        _stop()
        _run = run
        Thread(target=run.play, name='newsrs-playlist-preview', daemon=True).start()
        return _view()


@router.put('/volume')
def set_volume(data: PreviewVolume, request: Request):
    with _local_change(request), _guard:
        if not _run or _run.done.is_set() or _run.spec.entry_id != data.entry_id:
            raise HTTPException(409, 'Přehrávaný náhled se změnil.')
        _run.update(volume=data.volume)
        return _view()


@router.post('/stop')
def stop(request: Request):
    with _local_change(request), _guard:
        _stop()
        return _view()
