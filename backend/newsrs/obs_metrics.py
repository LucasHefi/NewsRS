"""Bounded, opt-in OBS broker samples; never imply platform delivery or audience."""
from datetime import datetime, timedelta, timezone
import math
import time
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing import Literal
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request

router = APIRouter(prefix='/api/v1/obs-metrics', tags=['obs-metrics'])
RETENTION_DAYS = 7
MAX_SAMPLES = 65000
MAX_INTERVAL = 30
MAX_BUCKETS = 2000


class MetricCoverage(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    bitrate_kbps: int = Field(ge=0, le=MAX_SAMPLES)
    fps: int = Field(ge=0, le=MAX_SAMPLES)
    frame_deltas: int = Field(ge=0, le=MAX_SAMPLES)
    cpu_percent: int = Field(ge=0, le=MAX_SAMPLES)
    memory_percent: int = Field(ge=0, le=MAX_SAMPLES)
    gpu_percent: int = Field(ge=0, le=MAX_SAMPLES)
    gpu_memory_percent: int = Field(ge=0, le=MAX_SAMPLES)


class MetricBucket(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    start: datetime
    segment: str
    state: Literal['active','inactive','reconnecting','unavailable']
    samples: int = Field(ge=1, le=MAX_SAMPLES)
    bitrate_kbps: float | None = Field(ge=0, le=1e9)
    fps: float | None = Field(ge=0, le=1000)
    skipped_delta: int | None = Field(ge=0, le=MAX_SAMPLES * 30000)
    frames_delta: int | None = Field(ge=0, le=MAX_SAMPLES * 30000)
    cpu_percent: float | None = Field(ge=0, le=100)
    memory_percent: float | None = Field(ge=0, le=100)
    gpu_percent: float | None = Field(ge=0, le=100)
    gpu_memory_percent: float | None = Field(ge=0, le=100)
    coverage: MetricCoverage

    @field_validator('segment')
    @classmethod
    def canonical_segment(cls, value):
        if str(UUID(value)) != value: raise ValueError('Neplatný segment.')
        return value

    @field_validator('start')
    @classmethod
    def utc_time(cls, value):
        if value.utcoffset() != timedelta(0): raise ValueError('Neplatný čas.')
        return value

    @model_validator(mode='after')
    def consistent(self):
        for name in ('bitrate_kbps','fps','cpu_percent','memory_percent','gpu_percent','gpu_memory_percent'):
            count = getattr(self.coverage, name)
            if count > self.samples or (count == 0) != (getattr(self, name) is None): raise ValueError('Neplatné pokrytí metrik.')
        if self.coverage.frame_deltas > self.samples or (self.coverage.frame_deltas == 0) != (self.skipped_delta is None): raise ValueError('Neplatné pokrytí počítadel.')
        if (self.skipped_delta is None) != (self.frames_delta is None): raise ValueError('Neplatná počítadla.')
        if self.skipped_delta is not None and self.skipped_delta > self.frames_delta: raise ValueError('Neplatná počítadla.')
        if self.frames_delta is not None and self.frames_delta > self.coverage.frame_deltas * 30000: raise ValueError('Neplatný počet snímků.')
        if self.state != 'active' and (self.bitrate_kbps is not None or self.skipped_delta is not None): raise ValueError('Neplatný stav.')
        if self.state == 'unavailable' and self.fps is not None: raise ValueError('Neplatný stav FPS.')
        return self


class MetricHistory(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    retention_days: Literal[7]
    max_samples: int = Field(ge=1, le=MAX_SAMPLES)
    bucket_seconds: int = Field(ge=10, le=3600)
    observed_until: datetime
    source: Literal['OBS broker a místní systém']
    samples: list[MetricBucket] = Field(max_length=MAX_BUCKETS)

    @model_validator(mode='after')
    def consistent(self):
        if self.observed_until.utcoffset() != timedelta(0): raise ValueError('Neplatný čas historie.')
        if sum(bucket.samples for bucket in self.samples) > self.max_samples: raise ValueError('Neplatný počet vzorků.')
        for bucket in self.samples:
            if bucket.start.microsecond or int(bucket.start.timestamp()) % self.bucket_seconds:
                raise ValueError('Neplatné zarovnání intervalu.')
        return self


def _number(value, minimum, maximum):
    return float(value) if type(value) in (int, float) and math.isfinite(value) and minimum <= value <= maximum else None


def _counter(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def system_values(system, current):
    try:
        observed = datetime.fromisoformat(system['observed_at'].replace('Z', '+00:00'))
        if observed.utcoffset() is None or not -5 <= (current - observed).total_seconds() <= 15: return None, None
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None, None
    try:
        cpu = _number(system['cpu']['utilization_percent'], 0, 100)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        cpu = None
    try:
        memory = system['memory']['values']
        total = _counter(memory['total_bytes']); used = _counter(memory['used_estimate_bytes'])
        percent = round(100 * used / total, 2) if total and used is not None and used <= total else None
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        percent = None
    return cpu, percent


def gpu_values(system, current):
    """Return only fresh GPU index 0 values; external watcher has its own clock."""
    try:
        observed=datetime.fromisoformat(system['observed_at'].replace('Z','+00:00'))
        if observed.utcoffset() is None or not -5 <= (current-observed).total_seconds() <= 15:return None,None
        gpu=system['gpu']
        if 'observed_at' in gpu:
            gpu_observed=datetime.fromisoformat(gpu['observed_at'].replace('Z','+00:00'))
            if gpu_observed.utcoffset() is None or not -2 <= (current-gpu_observed).total_seconds() <= 12:return None,None
        devices=gpu['devices']
        if not isinstance(devices,list) or len(devices)>32:return None,None
        matches=[entry for entry in devices if isinstance(entry,dict) and type(entry.get('index')) is int and entry['index']==0]
        if len(matches)!=1:return None,None
        device=matches[0]
        utilization=_number(device.get('utilization_percent'),0,100)
        total=_counter(device.get('memory_total_bytes'));used=_counter(device.get('memory_used_bytes'))
        memory=round(100*used/total,2) if total and used is not None and used<=total else None
        return utilization,memory
    except (AttributeError,KeyError,TypeError,ValueError,OverflowError):
        return None,None


class Sampler:
    """In-memory previous sample intentionally resets on process restart or failure."""
    def __init__(self):
        self.previous = None
        self.last_checked = None
        self.segment = str(uuid4())

    def sample(self, snapshot, system, current, monotonic):
        stamp = timestamp(current.isoformat())
        cpu, memory = system_values(system, current) if isinstance(system, dict) else (None, None)
        gpu, gpu_memory = gpu_values(system, current) if isinstance(system, dict) else (None, None)
        state = 'unavailable'
        values = None
        checked = None
        if isinstance(snapshot, dict):
            try:
                checked = datetime.fromisoformat(snapshot['checked_at'].replace('Z', '+00:00'))
                if checked.utcoffset() is None or not -5 <= (current - checked).total_seconds() <= 30: raise ValueError
                if type(snapshot['active']) is not bool or type(snapshot['reconnecting']) is not bool: raise ValueError
                counters = [_counter(snapshot[key]) for key in ('duration_ms', 'output_bytes', 'skipped_frames', 'total_frames')]
                if any(item is None for item in counters) or counters[2] > counters[3]: raise ValueError
                state = 'reconnecting' if snapshot['reconnecting'] else 'active' if snapshot['active'] else 'inactive'
                stats = snapshot.get('render_stats')
                fps = _number(stats.get('active_fps'), 0, 1000) if isinstance(stats, dict) else None
                values = (*counters, fps)
                # A cached or backwards response is not a new observation in
                # any output state. Keep the repeated timestamp as a watermark;
                # on clock rollback allow a later advancing observation to form
                # a new baseline in the new clock epoch.
                if self.last_checked is not None and checked <= self.last_checked:
                    if checked < self.last_checked and self.previous and current < self.previous['wall']:
                        self.last_checked = checked
                    state, values, checked = 'unavailable', None, None
                else:
                    self.last_checked = checked
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                state = 'unavailable'
                checked = None
        previous = self.previous
        bitrate = skipped = frames = None
        continuous = False
        if state == 'active' and previous and previous['state'] == 'active' and values:
            elapsed = monotonic - previous['monotonic']
            wall_elapsed = (current - previous['wall']).total_seconds()
            source_elapsed = (checked - previous['checked']).total_seconds()
            duration, output_bytes, skipped_frames, total_frames, _ = values
            old_duration, old_bytes, old_skipped, old_frames, _ = previous['values']
            dtime, dbytes = duration - old_duration, output_bytes - old_bytes
            dskip, dframes = skipped_frames - old_skipped, total_frames - old_frames
            continuous = (1 <= elapsed <= MAX_INTERVAL and 1 <= wall_elapsed <= MAX_INTERVAL and
                          1 <= source_elapsed <= MAX_INTERVAL and abs(source_elapsed - elapsed) <= 5 and
                          abs(wall_elapsed - elapsed) <= 5 and source_elapsed * 500 <= dtime <= source_elapsed * 2000 and
                          dbytes >= 0 and 0 <= dskip <= dframes and dframes <= 30000)
            if continuous:
                bitrate = _number(round(dbytes * 8 / source_elapsed / 1000, 2), 0, 1e9)
                skipped, frames = dskip, dframes
        elif previous and previous['state'] == state and state != 'active':
            elapsed = monotonic - previous['monotonic']
            wall_elapsed = (current - previous['wall']).total_seconds()
            continuous = 1 <= elapsed <= MAX_INTERVAL and 1 <= wall_elapsed <= MAX_INTERVAL and abs(wall_elapsed - elapsed) <= 5
        if not continuous:
            self.segment = str(uuid4())
        self.previous = {'state':state, 'values':values, 'wall':current, 'monotonic':monotonic, 'checked':checked}
        return {'observed_at':stamp, 'segment':self.segment, 'state':state,
                'bitrate_kbps':bitrate, 'fps': values[4] if values else None,
                'skipped_delta':skipped, 'frames_delta':frames, 'cpu_percent':cpu, 'memory_percent':memory, 'gpu_percent':gpu, 'gpu_memory_percent':gpu_memory}


def valid_sample(row):
    if type(row['id']) is not int or not 1 <= row['id'] <= 2**53 - 1: raise ValueError
    if timestamp(row['observed_at']) != row['observed_at'] or str(UUID(row['segment'])) != row['segment']: raise ValueError
    if row['state'] not in ('active', 'inactive', 'reconnecting', 'unavailable'): raise ValueError
    for key, maximum in (('bitrate_kbps', 1e9), ('fps', 1000), ('cpu_percent', 100), ('memory_percent', 100), ('gpu_percent', 100), ('gpu_memory_percent', 100)):
        if row.get(key) is not None and _number(row[key], 0, maximum) is None: raise ValueError
    skipped, frames = row['skipped_delta'], row['frames_delta']
    if (skipped is None) != (frames is None): raise ValueError
    if skipped is not None and (type(skipped) is not int or type(frames) is not int or not 0 <= skipped <= frames <= 30000): raise ValueError
    if row['state'] != 'active' and (row['bitrate_kbps'] is not None or skipped is not None): raise ValueError
    if row['state'] == 'unavailable' and row['fps'] is not None: raise ValueError


def record(session, revision, sample, current):
    """Fence in-flight samples after user disables/reconfigures observation."""
    session.execute(text('BEGIN IMMEDIATE'))
    monitor = session.execute(text('SELECT enabled,revision FROM obs_alert_monitor WHERE id=1')).mappings().one_or_none()
    if not monitor or not monitor['enabled'] or monitor['revision'] != revision:
        session.rollback(); return False
    session.execute(text('''INSERT INTO obs_metric_samples(observed_at,segment,state,bitrate_kbps,fps,skipped_delta,frames_delta,cpu_percent,memory_percent,gpu_percent,gpu_memory_percent)
        VALUES (:observed_at,:segment,:state,:bitrate_kbps,:fps,:skipped_delta,:frames_delta,:cpu_percent,:memory_percent,:gpu_percent,:gpu_memory_percent)'''), sample)
    _prune(session, current)
    session.commit(); return True


def _prune(session, current):
    cutoff = timestamp((current - timedelta(days=RETENTION_DAYS)).isoformat())
    session.execute(text('DELETE FROM obs_metric_samples WHERE observed_at < :cutoff'), {'cutoff':cutoff})
    session.execute(text('DELETE FROM obs_metric_samples WHERE id <= (SELECT id FROM obs_metric_samples ORDER BY id DESC LIMIT 1 OFFSET :limit)'), {'limit':MAX_SAMPLES})


def prune(session, current):
    session.execute(text('BEGIN IMMEDIATE'))
    _prune(session, current)
    session.commit()


def aggregate(rows, bucket_seconds):
    groups = []
    for row in rows:
        observed = datetime.fromisoformat(row['observed_at'].replace('Z', '+00:00'))
        bucket = int(observed.timestamp()) // bucket_seconds * bucket_seconds
        key = (bucket, row['segment'], row['state'])
        if not groups or groups[-1]['_key'] != key:
            groups.append({'_key':key, 'start':datetime.fromtimestamp(bucket, timezone.utc).isoformat(),
                'segment':row['segment'], 'state':row['state'], 'samples':0,
                '_values':{key:[] for key in ('bitrate_kbps','fps','cpu_percent','memory_percent','gpu_percent','gpu_memory_percent')},
                '_skipped':[], '_frames':[]})
        group = groups[-1]; group['samples'] += 1
        for name in group['_values']:
            if row[name] is not None: group['_values'][name].append(row[name])
        if row['skipped_delta'] is not None:
            group['_skipped'].append(row['skipped_delta']); group['_frames'].append(row['frames_delta'])
    output = []
    for group in groups:
        values = group.pop('_values'); group.pop('_key')
        skipped = group.pop('_skipped'); frames = group.pop('_frames')
        group['coverage'] = {name:len(items) for name,items in values.items()}
        group['coverage']['frame_deltas'] = len(skipped)
        for name, items in values.items(): group[name] = round(sum(items) / len(items), 2) if items else None
        group['skipped_delta'] = sum(skipped) if skipped else None
        group['frames_delta'] = sum(frames) if frames else None
        output.append(group)
    return output


@router.get('')
def history(response: Response, minutes: int = Query(default=60, ge=1, le=10080),
            bucket_seconds: int = Query(default=60, ge=10, le=3600), session: Session = Depends(session_for_request)):
    if minutes * 60 / bucket_seconds > 1440:
        raise HTTPException(422, 'Pro delší období zvolte větší interval agregace.')
    current = datetime.now(timezone.utc)
    cutoff = timestamp((current - timedelta(minutes=minutes)).isoformat())
    upper = timestamp((current + timedelta(seconds=5)).isoformat())
    rows = session.execute(text('SELECT * FROM obs_metric_samples WHERE observed_at >= :cutoff AND observed_at <= :upper ORDER BY id LIMIT :limit'),
                           {'cutoff':cutoff, 'upper':upper, 'limit':MAX_SAMPLES}).mappings().all()
    try:
        for row in rows: valid_sample(row)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(500, 'Historii metrik nelze ověřit.') from None
    response.headers['Cache-Control'] = 'private, no-store'
    samples = aggregate(rows, bucket_seconds)
    if len(samples) > MAX_BUCKETS:
        raise HTTPException(413, 'Výsledek obsahuje příliš mnoho změn stavu; zkraťte období.')
    return {'retention_days':RETENTION_DAYS, 'max_samples':MAX_SAMPLES, 'bucket_seconds':bucket_seconds, 'observed_until':current.isoformat(),
            'source':'OBS broker a místní systém', 'samples':samples}
