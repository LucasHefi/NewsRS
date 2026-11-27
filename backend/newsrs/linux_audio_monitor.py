"""A bounded, independently paced copy of the native playlist PCM."""
from array import array
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
import json
import logging
from threading import Condition, Thread

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from newsrs.linux_audio_output import (
    ENDPOINT_ID, VIRTUAL_ID, _available_here, _load_selection, _local_change,
    _machine_config, _output_connection, _save_config,
)
from newsrs.linux_pulse import PCM_RATE, PulseError, Sink

MAX_BLOCKS = 16
PREROLL_BLOCKS = 8
FADE_FRAMES = PCM_RATE // 100
log = logging.getLogger(__name__)
router = APIRouter(prefix='/api/v1/linux-audio-output')


class MonitorPrefs(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    selected: str | None = Field(default=None, pattern=f'^{ENDPOINT_ID}$')
    volume: int = Field(default=70, ge=0, le=100)


class MonitorChange(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    selected: str | None = Field(default=None, pattern=f'^{ENDPOINT_ID}$')
    volume: int | None = Field(default=None, ge=0, le=100)
    enabled: bool | None = None


def _prefs_file():
    output = _machine_config()
    return output.with_name(output.name.replace('-output.json', '-monitor.json'))


def _prefs():
    try:
        with _prefs_file().open(encoding='utf-8') as source:
            return MonitorPrefs.model_validate(json.loads(source.read(4097)))
    except FileNotFoundError:
        return MonitorPrefs()
    except (OSError, ValueError, ValidationError) as error:
        raise PulseError('Nastavení odposlechu nelze načíst.') from error


def monitor_target(sinks: list[Sink], selected: str | None, main: str | None):
    if selected is None or selected in (main, VIRTUAL_ID):
        raise PulseError('Vyberte pro odposlech jinou fyzickou zvukovku než hlavní výstup.')
    for sink in sinks:
        if sink.name == selected and sink.hardware:
            return sink
    raise PulseError('Vybraná fyzická zvukovka odposlechu není dostupná.')


@contextmanager
def _open_target(selected, main):
    with _output_connection() as pulse:
        with pulse.playback(monitor_target(pulse.sinks(), selected, main), monitoring=True) as output:
            yield output


@dataclass(frozen=True)
class Route:
    run: str
    main: str
    selected: str
    revision: int


def _render(pcm: bytes, gain: float, target: float, adjust: int):
    """Apply gain/fade and a small queue-driven rate correction to the copy."""
    if gain == target == 1.0 and not adjust:
        return pcm
    samples = array('h', pcm)
    frames = len(samples) // 2
    count = max(1, frames + adjust)
    if frames < 2:
        count = frames
    result = array('h')
    if count == 0:
        return b''
    scale = (frames - 1) / max(1, count - 1)
    for i in range(count):
        position = i * scale
        first = int(position)
        next_frame = min(first + 1, frames - 1)
        mix = position - first
        volume = gain + (target - gain) * min(1, (i + 1) / FADE_FRAMES)
        for channel in (0, 1):
            left = samples[2 * first + channel]
            right = samples[2 * next_frame + channel]
            result.append(round((left + (right - left) * mix) * volume))
    return result.tobytes()


def _fade_tail(pcm: bytes):
    if not pcm:
        return b''
    # Ramp from the most recent stereo sample to zero over 10 ms.
    samples = array('h', pcm[-4:] * FADE_FRAMES)
    result = array('h', (round(sample * (1 - (i // 2 + 1) / FADE_FRAMES))
                         for i, sample in enumerate(samples)))
    return result.tobytes()


class Monitor:
    def __init__(self):
        self.condition = Condition()
        self.blocks: deque[bytes] = deque(maxlen=MAX_BLOCKS)
        self.track: tuple[str, str] | None = None
        self.enabled = False
        self.prefs = MonitorPrefs()
        self.loaded = False
        self.revision = 0
        self.active: Route | None = None
        self.error = ''
        self.previewing = False
        self.opening = False
        self.worker: Thread | None = None

    def view(self):
        with self.condition:
            load = not self.loaded
        if load:
            try:
                saved = _prefs()
            except PulseError as error:
                return {**MonitorPrefs().model_dump(), 'enabled': False, 'state': 'error', 'message': str(error)}
            with self.condition:
                if not self.loaded:
                    self.prefs = saved
                    self.loaded = True
        with self.condition:
            route = self._route()
            if self.error:
                state = 'error'
            elif route is not None:
                state = 'active' if self.active == route else 'starting'
            elif self.enabled:
                state = 'waiting'
            else:
                state = 'off'
            return {**self.prefs.model_dump(), 'enabled': self.enabled, 'state': state, 'message': self.error}

    def configure(self, prefs: MonitorPrefs, requested: bool | None):
        # Disk writes never hold the lock used in the main PCM send path.
        with self.condition:
            save = prefs != self.prefs
        if save:
            _save_config(_prefs_file(), prefs.model_dump())
        with self.condition:
            enable = prefs.selected is not None and (self.enabled if requested is None else requested)
            if (enable, prefs.selected) != (self.enabled, self.prefs.selected):
                self.revision += 1
                self.blocks.clear()
            if requested is not None or prefs.selected != self.prefs.selected:
                self.error = ''
            self.prefs = prefs
            self.loaded = True
            self.enabled = enable
            if self.enabled and self.worker is None:
                self.worker = Thread(target=self._work, name='newsrs-linux-monitor', daemon=True)
                self.worker.start()
            self.condition.notify_all()

    def _route(self):
        if not self.previewing and self.track and self.enabled and self.prefs.selected is not None:
            return Route(*self.track, self.prefs.selected, self.revision)
        return None

    @contextmanager
    def source(self, run: str, main: str):
        with self.condition:
            self.track = (run, main)
            self.blocks.clear()
            self.condition.notify_all()

        def publish(pcm: bytes):
            with self.condition:
                if not self.previewing and self.enabled and self.track == (run, main):
                    # Keep recent audio. A slow monitor may lose its own
                    # samples, but the main branch never waits for its device.
                    self.blocks.append(pcm)
                    self.condition.notify()

        try:
            yield publish
        finally:
            with self.condition:
                if self.track == (run, main):
                    self.track = None
                    self.blocks.clear()
                    self.condition.notify_all()

    @contextmanager
    def preview(self):
        with self.condition:
            self.previewing = True
            self.blocks.clear()
            self.condition.notify_all()
        try:
            with self.condition:
                if not self.condition.wait_for(lambda: not self.opening, timeout=3):
                    raise PulseError('Odposlech zatím neuvolnil zařízení.')
            yield
        finally:
            with self.condition:
                self.previewing = False
                self.blocks.clear()
                self.condition.notify_all()

    def _work(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self._route() is not None)
                route = self._route()
                self.condition.wait_for(
                    lambda: self._route() != route or len(self.blocks) >= PREROLL_BLOCKS, timeout=.20,
                )
                if self._route() != route or not self.blocks:
                    continue
                self.opening = True
            try:
                with _open_target(route.selected, route.main) as output:
                    self._play(route, output)
            except PulseError as error:
                self._disarm(route, f'Odposlech se zastavil. {error}')
            except Exception:
                log.exception('Unexpected Linux monitor error')
                self._disarm(route, 'Odposlech se neočekávaně zastavil.')
            finally:
                with self.condition:
                    self.opening = False
                    self.condition.notify_all()
                    if self.active == route:
                        self.active = None

    def _disarm(self, route, message):
        with self.condition:
            if self._route() != route:
                return
            self.enabled = False
            self.error = message
            self.blocks.clear()

    def _play(self, route, output):
        gain, previous = 0.0, b''
        fill = 0.0
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self._route() != route or self.blocks)
                current = self._route()
                if current != route:
                    break
                pcm = self.blocks.popleft()
                backlog = len(self.blocks)
                volume = self.prefs.volume / 100
            # PipeWire aligns the device clocks. Interpolate away up to two
            # frames only when the app's monitor queue keeps growing. Extending
            # PCM just because this queue is empty can add latency over time.
            fill += (backlog - fill) * .02
            adjust = -max(0, min(2, round(fill - 4.0)))
            previous = _render(pcm, gain, volume, adjust)
            output.write(previous)
            gain = volume
            with self.condition:
                if self._route() == route:
                    self.active = route
        if previous:
            output.write(_fade_tail(previous))
            output.drain()


monitor = Monitor()


@router.get('/monitor')
def monitor_status(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    if not _available_here(request):
        return {'state': 'unsupported'}
    return monitor.view()


@router.put('/monitor')
def set_monitor(request: Request, change: MonitorChange, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    with _local_change(request):
        before = monitor.view()
        selected = change.selected if 'selected' in change.model_fields_set else before['selected']
        volume = before['volume'] if change.volume is None else change.volume
        if change.enabled is True or (selected is not None and selected != before['selected']):
            main = _load_selection()
            if change.enabled is True and main is None:
                raise PulseError('Nejdřív vyberte hlavní zvukový výstup.')
            with _output_connection() as pulse:
                monitor_target(pulse.sinks(), selected, main)
        if selected != before['selected']:
            from newsrs.playlist_preview import stop_for_device_change
            stop_for_device_change()
        monitor.configure(MonitorPrefs(selected=selected, volume=volume), change.enabled)
        return monitor.view()
