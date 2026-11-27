"""Play one verified playlist entry through the selected audio device.

The browser still owns playlist order, rules, and the existing playback lease.
This transport only consumes PCM while that lease is valid.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import sys
import tempfile
from threading import Event, Lock, Thread
import time
import wave

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.feeds import session_for_request
from newsrs.linux_audio_output import ENDPOINT_ID, _available_here, _load_selection, open_selected_output
from newsrs.linux_audio_monitor import monitor
from newsrs.linux_pulse import FRAME_BYTES, PCM_RATE, PulseError
from newsrs.music_encoding import audio_name, decode_flac
from newsrs.models import MusicArtifact, PlaylistEntry
from newsrs.playback_lease import LeaseRequest, TOKEN, _lease, _matches, _playable
from newsrs.tracks import _canonical, _open_artifact

router = APIRouter(prefix='/api/v1/linux-audio-output/playlist', tags=['playback'])
BLOCK_FRAMES = 960
RECHECK_SECONDS = 0.30
log = logging.getLogger(__name__)


class TrackInvalid(RuntimeError):
    pass


class LeaseLost(RuntimeError):
    pass


class RunRequest(LeaseRequest):
    run_id: str

    @field_validator('run_id')
    @classmethod
    def canonical_run(cls, value):
        if not _canonical(value):
            raise ValueError('Neplatná relace zvukového výstupu.')
        return value


class StartRequest(RunRequest):
    entry_id: str
    device: str = Field(pattern=f'^{ENDPOINT_ID}$')
    position: float = Field(ge=0, le=604800, allow_inf_nan=False)

    @field_validator('entry_id')
    @classmethod
    def canonical_entry(cls, value):
        if not _canonical(value):
            raise ValueError('Neplatná položka playlistu.')
        return value


def _require_local(request: Request):
    if not _available_here(request):
        raise HTTPException(403, 'Tento přehrávač je dostupný jen v místní relaci na podporovaném systému.')


def _check_lease(session: Session, token: str):
    row = _lease(session)
    if not _matches(row, token) or row['expires_unix'] <= time.time():
        raise LeaseLost('Oprávnění k přehrávání vypršelo.')


def _check_entry(session: Session, token: str, entry_id: str):
    _check_lease(session, token)
    entry = session.get(PlaylistEntry, entry_id)
    if not _playable(session, entry):
        raise TrackInvalid('Skladba nebo její zdroj již nejsou schválené či dostupné.')
    return session.get(MusicArtifact, entry.artifact_id)


@dataclass
class TrackRun:
    spec: StartRequest = field(repr=False)
    database: Path
    cancel: Event = field(default_factory=Event)
    done: Event = field(default_factory=Event)
    guard: Lock = field(default_factory=Lock)
    phase: str = 'starting'
    position: float = 0
    duration: float | None = None
    message: str = ''

    def state(self):
        with self.guard:
            return {'phase': self.phase, 'position': self.position,
                    'duration': self.duration, 'message': self.message}

    def update(self, **values):
        with self.guard:
            for name, value in values.items():
                setattr(self, name, value)

    def play(self):
        engine = None
        final_phase, message = 'stopped', ''
        try:
            engine = create_sqlite_engine(self.database)
            with Session(engine) as session:
                if self._write(session):
                    final_phase = 'ended'
        except TrackInvalid as error:
            final_phase, message = 'invalid', str(error)
        except LeaseLost as error:
            final_phase, message = 'error', str(error)
        except PulseError as error:
            final_phase, message = 'device_lost', str(error)
        except (OSError, EOFError, wave.Error, HTTPException):
            final_phase, message = 'invalid', 'Zvukový soubor se změnil nebo je poškozený.'
        except SQLAlchemyError:
            final_phase, message = 'error', 'Stav playlistu nelze ověřit.'
        except Exception:
            log.exception('Unexpected Linux playlist output error')
            final_phase, message = 'error', 'Zvukový výstup se neočekávaně zastavil.'
        finally:
            if engine is not None:
                engine.dispose()
            if self.cancel.is_set():
                final_phase, message = 'stopped', ''
            self.update(phase=final_phase, message=message)
            self.done.set()

    def _artifact(self, session):
        return _check_entry(session, self.spec.token, self.spec.entry_id)

    @contextmanager
    def _route(self):
        with (open_selected_output(expected=self.spec.device) as output,
              monitor.source(self.spec.run_id, self.spec.device) as publish):
            def write(pcm):
                output.write(pcm)
                publish(pcm)
            yield output, write

    def _write(self, session):
        session.execute(text('BEGIN'))
        artifact = self._artifact(session)
        identity = (artifact.id, artifact.sha256, artifact.size_bytes, artifact.audio_format)
        frames = artifact.frames
        fd, signature = _open_artifact(artifact, with_signature=True)
        session.rollback()
        path = self.database.parent / 'music-artifacts' / audio_name(identity[0], identity[3])

        def revalidate():
            session.execute(text('BEGIN'))
            try:
                current = self._artifact(session)
                if sys.platform == 'win32':
                    from newsrs.windows_files import open_existing_regular_file

                    # Windows path metadata and handle metadata can report
                    # different creation times for the same NTFS file.
                    check_fd = open_existing_regular_file(path)
                    try:
                        info = os.fstat(check_fd)
                    finally:
                        os.close(check_fd)
                else:
                    info = path.lstat()
                if ((current.id, current.sha256, current.size_bytes, current.audio_format) != identity
                        or (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) != signature):
                    raise TrackInvalid('Zvukový soubor se během přehrávání změnil.')
            finally:
                session.rollback()

        with os.fdopen(fd, 'rb') as source:
            if identity[3] == 'flac':
                with tempfile.TemporaryFile(mode='w+b') as pcm:
                    decode_flac(source.fileno(), pcm, frames)
                    pcm.seek(0)
                    with wave.open(pcm, 'rb') as audio:
                        return self._send(audio, frames * FRAME_BYTES, revalidate)
            source.seek(0)
            with wave.open(source, 'rb') as audio:
                return self._send(audio, identity[2], revalidate)

    def _send(self, audio, byte_size, revalidate):
        frames = audio.getnframes()
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getcomptype()) != (
            2, 2, PCM_RATE, 'NONE'
        ) or not 0 < frames <= byte_size // FRAME_BYTES:
            raise TrackInvalid('Skladba nemá podporovaný stereo formát PCM 48 kHz.')
        start = min(frames, round(self.spec.position * PCM_RATE))
        audio.setpos(start)
        self.update(position=start / PCM_RATE, duration=frames / PCM_RATE)
        if self.cancel.is_set():
            return False
        with self._route() as (output, write):
            revalidate()
            if self.cancel.is_set():
                return False
            self.update(phase='playing')
            checked_at = time.monotonic()
            submitted = start
            while submitted < frames and not self.cancel.is_set():
                now = time.monotonic()
                if now - checked_at >= RECHECK_SECONDS:
                    revalidate()
                    checked_at = now
                count = min(BLOCK_FRAMES, frames - submitted)
                pcm = audio.readframes(count)
                if len(pcm) != count * FRAME_BYTES:
                    raise TrackInvalid('Skladba má neúplná zvuková data.')
                write(pcm)
                submitted += count
                played = output.played_seconds()
                if played is not None:
                    self.update(position=min(submitted / PCM_RATE, start / PCM_RATE + played))
            if self.cancel.is_set():
                return False
            output.drain(cancelled=self.cancel.is_set)
            if self.cancel.is_set():
                return False
            self.update(position=frames / PCM_RATE)
            return True


guard = Lock()
track_run: TrackRun | None = None


def output_activity(lease):
    with guard:
        current = track_run
        if current is None or not _matches(lease, current.spec.token):
            return None
        return {'device': current.spec.device, 'phase': current.state()['phase']}


@router.get('/mode')
def mode(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    if not _available_here(request):
        return {'selected': None}
    try:
        return {'selected': _load_selection()}
    except PulseError as error:
        raise HTTPException(409, str(error)) from error


@router.post('/start')
def start(data: StartRequest, request: Request, response: Response, session: Session = Depends(session_for_request)):
    global track_run
    _require_local(request)
    response.headers['Cache-Control'] = 'no-store'
    with guard:
        previous = track_run
        session.execute(text('BEGIN'))
        try:
            _check_lease(session, data.token)
            if previous and previous.spec == data:
                return previous.state()
            if previous and not previous.done.is_set():
                raise HTTPException(409, 'Předchozí zvukový výstup se ještě ukončuje.')
        except LeaseLost as error:
            raise HTTPException(409, str(error)) from error
        finally:
            session.rollback()
        candidate = TrackRun(data, default_database_path(), position=data.position)
        thread = Thread(target=candidate.play, name='newsrs-linux-playback', daemon=True)
        thread.start()
        track_run = candidate
        return candidate.state()


def _owned_run(request: Request, data: RunRequest, response: Response):
    _require_local(request)
    response.headers['Cache-Control'] = 'no-store'
    with guard:
        current = track_run
        if (current and current.spec.run_id == data.run_id and TOKEN.fullmatch(data.token)
                and current.spec.token == data.token):
            return current
    raise HTTPException(404, 'Relace zvukového výstupu už není dostupná.')


@router.post('/status')
def status(data: RunRequest, request: Request, response: Response):
    return _owned_run(request, data, response).state()


@router.post('/stop')
def stop(data: RunRequest, request: Request, response: Response):
    current = _owned_run(request, data, response)
    current.cancel.set()
    if not current.done.wait(3):
        raise HTTPException(503, 'Zvukový výstup se nepodařilo včas zastavit.')
    return current.state()
