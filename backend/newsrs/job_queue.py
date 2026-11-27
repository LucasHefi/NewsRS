"""Durable job ledger for the separately supervised music worker.

A lease fences database state, not an OS process or filesystem. Expired jobs
are interrupted, never automatically retried. The supervisor stops its process
before recording completion and publishes validated artifacts atomically.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
import json
import math
import re
import time
from typing import Callable
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from newsrs.lyrics import _current, _document_sources_confirmed
from newsrs.music_encoding import AudioFormat
from newsrs.music_duration import duration_supported
from newsrs.models import (ArticleRevision, GenerationJob, GenerationJobEvent, MusicModelPreference,
                           GenerationJobAgentEvent, LyricDocument, LyricRevision, MusicArtifact, MusicStyle, MusicStyleRevision, utc_now)


class JobConflict(Exception):
    pass


class JobNotFound(Exception):
    pass


class LeaseLost(Exception):
    pass


@dataclass(frozen=True)
class JobSpec:
    lyric_revision_id: str
    engine: str
    model: str
    duration_seconds: int
    seed: int
    max_attempts: int = 1
    style: str = ""
    steps: int = 8
    retry_of_job_id: str | None = None
    prevent_early_end: bool = False
    style_revision_id: str | None = None
    creation_set_revision_id: str | None = None
    audio_format: AudioFormat = "wav"

    def __post_init__(self):
        if (not isinstance(self.lyric_revision_id, str) or not 1 <= len(self.lyric_revision_id) <= 36
                or not isinstance(self.engine, str) or self.engine not in {"acestep", "yue2"}
                or not isinstance(self.model, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", self.model)
                or type(self.duration_seconds) is not int or not 1 <= self.duration_seconds <= 600
                or type(self.seed) is not int or not 0 <= self.seed <= 2**31 - 1
                or type(self.max_attempts) is not int or not 1 <= self.max_attempts <= 10
                or not isinstance(self.style, str) or len(self.style) > 500
                or any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in self.style)
                or type(self.steps) is not int or not 1 <= self.steps <= 64
                or self.audio_format not in ("wav", "flac")
                or type(self.prevent_early_end) is not bool
                or (self.prevent_early_end and self.engine != 'yue2')
                or (self.engine == "yue2" and not duration_supported(self.model, self.duration_seconds, self.prevent_early_end))):
            raise ValueError("Neplatné parametry úlohy.")
        if self.retry_of_job_id is not None:
            try:
                if str(UUID(self.retry_of_job_id)) != self.retry_of_job_id:
                    raise ValueError
            except (ValueError, TypeError, AttributeError):
                raise ValueError("Neplatný identifikátor původní úlohy.") from None
        for identifier in (self.style_revision_id, self.creation_set_revision_id):
            if identifier is None: continue
            try:
                if str(UUID(identifier)) != identifier:
                    raise ValueError
            except (ValueError, TypeError, AttributeError):
                raise ValueError('Neplatný identifikátor verze stylu nebo sady.') from None

    def fingerprint(self) -> str:
        values = {"lyric_revision_id": self.lyric_revision_id, "engine": self.engine, "model": self.model,
                  "duration_seconds": self.duration_seconds, "seed": self.seed, "max_attempts": self.max_attempts}
        # Preserve the fingerprint of requests written before these optional
        # parameters existed, so migration does not break idempotency.
        if self.style or self.steps != 8:
            values.update(style=self.style, steps=self.steps)
        if self.retry_of_job_id is not None:
            values["retry_of_job_id"] = self.retry_of_job_id
        if self.prevent_early_end:
            values['prevent_early_end'] = True
        if self.style_revision_id is not None:
            values['style_revision_id'] = self.style_revision_id
        if self.creation_set_revision_id is not None:
            values['creation_set_revision_id'] = self.creation_set_revision_id
        if self.audio_format != "wav":
            values["audio_format"] = self.audio_format
        return sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class JobSnapshot:
    id: str
    lyric_revision_id: str
    retry_of_job_id: str | None
    engine: str
    model: str
    style: str
    style_revision_id: str | None
    creation_set_revision_id: str | None
    steps: int
    prevent_early_end: bool
    duration_seconds: int
    audio_format: AudioFormat
    seed: int
    status: str
    attempt: int
    max_attempts: int
    progress: float | None
    result_id: str | None
    failure_code: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Lease:
    job: JobSnapshot
    token: str = field(repr=False)
    until: datetime


def _snapshot(job: GenerationJob) -> JobSnapshot:
    values = {name: getattr(job, name) for name in JobSnapshot.__dataclass_fields__}
    if values['engine'] == 'yue2_len': values['engine'] = 'yue2'
    return JobSnapshot(**values)


def _event(session: Session, job: GenerationJob, event: str, now: datetime, *, agent: bool = False) -> None:
    last = session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id == job.id)) or 0
    row = GenerationJobEvent(job_id=job.id, sequence=last + 1, event=event, attempt=job.attempt, created_at=now)
    session.add(row)
    if agent:
        session.flush()
        session.add(GenerationJobAgentEvent(event_id=row.id))


def _agent_queued(session: Session, job_id: str) -> bool:
    return bool(session.scalar(select(GenerationJobAgentEvent.event_id).join(
        GenerationJobEvent, GenerationJobEvent.id == GenerationJobAgentEvent.event_id).where(
        GenerationJobEvent.job_id == job_id, GenerationJobEvent.sequence == 1, GenerationJobEvent.event == 'queued')))


def _load(session: Session, job_id: str) -> GenerationJob:
    job = session.get(GenerationJob, job_id)
    if job is None:
        raise JobNotFound("Úloha nebyla nalezena.")
    return job


def _owned(job: GenerationJob, token: str, now: datetime) -> None:
    if (job.status not in {"running", "cancel_requested"} or not isinstance(token, str)
            or job.lease_token != token or job.lease_until is None or job.lease_until <= now):
        raise LeaseLost("Platnost pověření úlohy skončila.")


def _lyric_currently_approved(session: Session, lyric: LyricRevision) -> bool:
    document = session.get(LyricDocument, lyric.document_id)
    return bool(document.deleted_at is None and lyric.status == "approved" and _current(session, document.id).id == lyric.id
                and _document_sources_confirmed(session, document))


class JobQueue:
    def __init__(self, engine: Engine, clock: Callable[[], datetime] = utc_now):
        self.engine = engine
        self.clock = clock

    def enqueue(self, key: str, spec: JobSpec, *, agent: bool = False, expected_parent: tuple[str, int] | None = None) -> tuple[JobSnapshot, bool]:
        if type(agent) is not bool:
            raise ValueError('Neplatný původ požadavku.')
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key):
            raise ValueError("Neplatný identifikátor požadavku.")
        fingerprint = spec.fingerprint()
        with Session(self.engine) as session:
            session.execute(text("BEGIN IMMEDIATE"))
            existing = session.scalar(select(GenerationJob).where(GenerationJob.idempotency_key == key))
            if existing:
                if existing.request_hash != fingerprint or (agent and not _agent_queued(session, existing.id)):
                    raise JobConflict("Identifikátor již patří jinému požadavku.")
                return _snapshot(existing), False
            if spec.retry_of_job_id is not None:
                parent = session.get(GenerationJob, spec.retry_of_job_id)
                if parent is None or parent.status not in {"interrupted", "failed"}:
                    raise JobConflict("Opakovat lze pouze přerušenou nebo neúspěšnou úlohu.")
                if expected_parent is not None:
                    sequence = session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id == parent.id))
                    if (parent.status, sequence) != expected_parent:
                        raise JobConflict("Stav úlohy se změnil; načtěte jej znovu.")
                parent_values = _snapshot(parent)
                if any((getattr(parent_values, name) != getattr(spec, name)) for name in
                       ("lyric_revision_id", "engine", "model", "duration_seconds", "seed", "style", "style_revision_id", "creation_set_revision_id", "steps", "prevent_early_end", "audio_format")):
                    raise JobConflict("Zadání opakování neodpovídá původní úloze.")
                if session.scalar(select(GenerationJob.id).where(GenerationJob.retry_of_job_id == parent.id)) is not None:
                    raise JobConflict("Tato úloha už má opakování; najdete jej ve frontě.")
            else:
                if spec.creation_set_revision_id is not None:
                    from fastapi import HTTPException
                    from newsrs.creation_sets import require_current_revision
                    try: require_current_revision(session, spec.creation_set_revision_id)
                    except HTTPException as error: raise JobConflict(str(error.detail)) from None
                if spec.style_revision_id is not None:
                    revision = session.get(MusicStyleRevision, spec.style_revision_id)
                    latest = session.scalar(select(MusicStyleRevision).join(MusicStyle).where(
                                            MusicStyleRevision.style_id == revision.style_id, MusicStyle.deleted_at.is_(None))
                                            .order_by(MusicStyleRevision.sequence.desc()).limit(1)) if revision else None
                    if not revision or not latest or latest.id != revision.id or not revision.enabled:
                        raise JobConflict('Hudební styl se změnil, je pozastavený nebo byl smazán. Vyberte dostupný styl.')
            pending = session.scalar(select(func.count()).select_from(GenerationJob).where(
                GenerationJob.status.in_(["queued", "running", "cancel_requested"])))
            if pending >= 20:
                raise JobConflict("Fronta je plná; nejprve dokončete nebo zrušte některou úlohu.")
            lyric = session.get(LyricRevision, spec.lyric_revision_id)
            if lyric is None:
                raise JobConflict("Schválený text nebyl nalezen.")
            if not _lyric_currently_approved(session, lyric):
                raise JobConflict("Text nebo jeho zdroj již není aktuálně schválený.")
            now = self.clock()
            job = GenerationJob(idempotency_key=key, request_hash=fingerprint,
                lyric_revision_id=lyric.id, retry_of_job_id=spec.retry_of_job_id, engine='yue2_len' if spec.prevent_early_end else spec.engine, model=spec.model,
                style=spec.style, style_revision_id=spec.style_revision_id, creation_set_revision_id=spec.creation_set_revision_id, steps=spec.steps, prevent_early_end=spec.prevent_early_end,
                duration_seconds=spec.duration_seconds, audio_format=spec.audio_format, seed=spec.seed, status="queued", attempt=0,
                max_attempts=spec.max_attempts, created_at=now, updated_at=now)
            session.add(job); session.flush(); _event(session, job, "queued", now, agent=agent)
            result = _snapshot(job); session.commit()
            return result, True

    def get(self, job_id: str) -> JobSnapshot:
        with Session(self.engine) as session:
            return _snapshot(_load(session, job_id))

    def claim(self, lease_seconds: int = 30, *, engine: str | None = None, model: str | None = None,
              job_id: str | None = None, expected_sequence: int | None = None, not_after: float | None = None,
              expected_preference_revision: int | None = None) -> Lease | None:
        if type(lease_seconds) is not int or not 5 <= lease_seconds <= 300:
            raise ValueError("Neplatná délka pověření.")
        if (job_id is None)!=(expected_sequence is None):
            raise ValueError('Chybí identita nebo verze úlohy.')
        if not_after is not None and (job_id is None or type(not_after) not in (int,float) or not math.isfinite(not_after) or not_after<0):
            raise ValueError('Neplatná platnost úlohy.')
        if expected_preference_revision is not None and (job_id is None or type(expected_preference_revision) is not int or not 0<=expected_preference_revision<2**31):
            raise ValueError('Neplatná verze zdroje modelu.')
        if job_id is not None:
            try:
                if str(UUID(job_id)) != job_id or type(expected_sequence) is not int or not 1 <= expected_sequence < 2**31:raise ValueError
            except (ValueError,TypeError,AttributeError):raise ValueError('Neplatná identita nebo verze úlohy.') from None
        with Session(self.engine) as session:
            session.execute(text("BEGIN IMMEDIATE"))
            if not_after is not None and time.time()>=not_after:
                session.commit(); return None
            if expected_preference_revision is not None:
                preference=session.get(MusicModelPreference,'main')
                if preference is None or preference.revision!=expected_preference_revision:
                    session.commit(); return None
            now = self.clock()
            while True:
                query = select(GenerationJob).where(GenerationJob.status == "queued")
                if job_id is not None:
                    query = query.where(GenerationJob.id == job_id)
                if engine is not None:
                    query = query.where(GenerationJob.engine.in_(['yue2', 'yue2_len']) if engine == 'yue2' else GenerationJob.engine == engine)
                if model is not None:
                    query = query.where(GenerationJob.model == model)
                job = session.scalar(query.order_by(GenerationJob.created_at, GenerationJob.id).limit(1))
                if job is None:
                    session.commit(); return None
                if job_id is not None:
                    sequence = session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id == job.id))
                    if sequence != expected_sequence:
                        session.commit(); return None
                if _lyric_currently_approved(session, session.get(LyricRevision, job.lyric_revision_id)):
                    break
                if not_after is not None and time.time()>=not_after:
                    session.commit(); return None
                job.status = "failed"; job.failure_code = "source_changed"; job.updated_at = now
                _event(session, job, "source_changed", now); session.flush()
                if job_id is not None:
                    session.commit(); return None
            if not_after is not None and time.time()>=not_after:
                session.commit(); return None
            job.status = "running"; job.attempt += 1; job.lease_token = str(uuid4())
            job.lease_until = now + timedelta(seconds=lease_seconds); job.updated_at = now
            _event(session, job, "started", now)
            result = Lease(_snapshot(job), job.lease_token, job.lease_until)
            session.commit(); return result

    def heartbeat(self, job_id: str, token: str, lease_seconds: int = 30, progress: float | None = None) -> bool:
        if (type(lease_seconds) is not int or not 5 <= lease_seconds <= 300
                or (progress is not None and (type(progress) not in (float, int) or not math.isfinite(progress) or not 0 <= progress <= 1))):
            raise ValueError("Neplatný stav úlohy.")
        with Session(self.engine) as session:
            session.execute(text("BEGIN IMMEDIATE")); job = _load(session, job_id); now = self.clock(); _owned(job, token, now)
            if job.status == "running" and not _lyric_currently_approved(session, session.get(LyricRevision, job.lyric_revision_id)):
                # The supervisor must stop the owned process before recording a
                # terminal state. If it crashes while stopping, lease expiry
                # remains the honest fallback.
                raise JobConflict("Text nebo jeho zdroj se během generování změnil.")
            if progress is not None and job.status == "running":
                if job.progress is not None and progress < job.progress:
                    raise JobConflict("Průběh úlohy nelze vrátit zpět.")
                job.progress = float(progress)
            job.lease_until = now + timedelta(seconds=lease_seconds); job.updated_at = now
            cancelled = job.status == "cancel_requested"
            session.commit(); return cancelled

    def lyric_for_worker(self, job_id: str, token: str) -> str:
        with Session(self.engine) as session:
            session.execute(text("BEGIN")); job = _load(session, job_id); now = self.clock(); _owned(job, token, now)
            lyric = session.get(LyricRevision, job.lyric_revision_id)
            if job.status != "running" or not _lyric_currently_approved(session, lyric):
                raise JobConflict("Text nebo jeho zdroj již není aktuálně schválený.")
            return lyric.body

    def cancel(self, job_id: str) -> JobSnapshot:
        return self._cancel(job_id)[0]

    def cancel_agent(self, job_id: str, expected_sequence: int, expected_status: str) -> tuple[JobSnapshot, bool]:
        if (type(expected_sequence) is not int or not 1 <= expected_sequence < 2**31 - 1
                or expected_status not in {'queued', 'running', 'cancel_requested', 'cancelled'}):
            raise ValueError('Neplatný očekávaný stav úlohy.')
        return self._cancel(job_id, expected_sequence=expected_sequence, expected_status=expected_status, agent=True)

    def cancel_agent_recoverable(self, request_key: str, job_id: str, expected_sequence: int, expected_status: str) -> dict:
        """Commit the state transition, event and immutable request receipt together."""
        if (type(expected_sequence) is not int or not 1 <= expected_sequence < 2**31 - 1
                or expected_status not in {'queued', 'running', 'cancel_requested', 'cancelled'}):
            raise ValueError('Neplatný očekávaný stav úlohy.')
        try:
            if str(UUID(request_key)) != request_key:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise ValueError('Neplatný identifikátor žádosti.') from None
        with Session(self.engine) as session:
            session.execute(text('BEGIN IMMEDIATE'))
            row = session.execute(text('SELECT * FROM agent_job_cancellations WHERE request_key=:key'), {'key': request_key}).mappings().one_or_none()
            if row is not None:
                if (row['job_id'], row['expected_status'], row['expected_sequence']) != (job_id, expected_status, expected_sequence):
                    raise JobConflict('Identifikátor žádosti již patří jinému zadání.')
                from newsrs.agent_jobs import validate_cancellation_row
                try:
                    result = validate_cancellation_row(session, row).model_dump()
                except (TypeError, ValueError, KeyError):
                    raise JobConflict('Potvrzení storna nebo navazující událost nejsou platné.') from None
                session.commit(); return result
            job = _load(session, job_id)
            from newsrs.music_api import supported_jobs
            if session.scalar(select(GenerationJob.id).where(GenerationJob.id == job.id, supported_jobs())) is None:
                raise JobNotFound('Hudební úloha nebyla nalezena.')
            sequence = session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id == job.id)) or 0
            if sequence != expected_sequence or job.status != expected_status:
                raise JobConflict('Úloha se změnila. Načtěte její aktuální stav.')
            if session.execute(text('SELECT count(*) FROM agent_job_cancellations')).scalar_one() >= 100000:
                raise JobConflict('Historie žádostí je plná.')
            changed = job.status in {'running', 'queued'}
            if changed:
                job.status = 'cancel_requested' if job.status == 'running' else 'cancelled'
                job.updated_at = self.clock()
                _event(session, job, job.status, job.updated_at, agent=True)
            result = {'request_key': request_key, 'job_id': job_id, 'expected_status': expected_status,
                      'expected_sequence': expected_sequence, 'result_status': job.status,
                      'result_sequence': expected_sequence + int(changed), 'changed': changed}
            session.flush()
            session.execute(text('''INSERT INTO agent_job_cancellations
                (request_key,job_id,expected_status,expected_sequence,result_status,result_sequence,changed)
                VALUES (:request_key,:job_id,:expected_status,:expected_sequence,:result_status,:result_sequence,:changed)'''), result)
            session.commit(); return result

    def _cancel(self, job_id: str, *, expected_sequence: int | None = None, expected_status: str | None = None,
                agent: bool = False) -> tuple[JobSnapshot, bool]:
        with Session(self.engine) as session:
            session.execute(text("BEGIN IMMEDIATE")); job = _load(session, job_id); now = self.clock()
            if agent:
                # Use the same supported-job boundary as the read endpoint,
                # within the transaction that performs the transition.
                from newsrs.music_api import supported_jobs
                if session.scalar(select(GenerationJob.id).where(GenerationJob.id == job.id, supported_jobs())) is None:
                    raise JobNotFound('Hudební úloha nebyla nalezena.')
            if expected_sequence is not None:
                sequence = session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id == job.id)) or 0
                if sequence != expected_sequence or job.status != expected_status:
                    raise JobConflict('Úloha se změnila. Načtěte její aktuální stav.')
            if job.status in {"succeeded", "failed"}:
                raise JobConflict("Ukončenou úlohu nelze stornovat.")
            if job.status == "interrupted":
                raise JobConflict("U přerušené úlohy není potvrzeno ukončení procesu.")
            changed = job.status in {'running', 'queued'}
            if job.status == "running":
                job.status = "cancel_requested"; job.updated_at = now; _event(session, job, "cancel_requested", now, agent=agent)
            elif job.status == "queued":
                job.status = "cancelled"; job.updated_at = now; _event(session, job, "cancelled", now, agent=agent)
            result = _snapshot(job); session.commit(); return result, changed

    def acknowledge_cancel(self, job_id: str, token: str) -> JobSnapshot:
        with Session(self.engine) as session:
            session.execute(text("BEGIN IMMEDIATE")); job = _load(session, job_id); now = self.clock(); _owned(job, token, now)
            if job.status != "cancel_requested":
                raise JobConflict("Storno nebylo požadováno.")
            job.status = "cancelled"; job.lease_token = None; job.lease_until = None; job.updated_at = now
            _event(session, job, "cancelled", now); result = _snapshot(job); session.commit(); return result

    def finish_artifact(self, job_id: str, token: str, digest: str, metadata: dict[str, int], *, audio_format: AudioFormat = "wav") -> JobSnapshot:
        fields = {"bytes", "frames", "sample_rate", "channels", "sample_width"}
        if (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not isinstance(metadata, dict) or set(metadata) != fields
                or any(type(value) is not int for value in metadata.values())
                or metadata["bytes"] <= 0 or metadata["frames"] <= 0
                or (metadata["sample_rate"], metadata["channels"], metadata["sample_width"]) != (48000, 2, 2)):
            raise ValueError("Neplatná metadata výsledku.")
        with Session(self.engine) as session:
            session.execute(text("BEGIN IMMEDIATE")); job = _load(session, job_id); now = self.clock(); _owned(job, token, now)
            if job.status != "running":
                raise JobConflict("Stornovanou úlohu nelze dokončit.")
            if audio_format != job.audio_format:
                raise JobConflict("Výsledný formát zvuku neodpovídá zadání.")
            if not _lyric_currently_approved(session, session.get(LyricRevision, job.lyric_revision_id)):
                job.status = "failed"; job.lease_token = None; job.lease_until = None
                job.failure_code = "source_changed"; job.updated_at = now
                _event(session, job, "source_changed", now); session.commit()
                raise JobConflict("Text nebo jeho zdroj se během generování změnil.")
            session.add(MusicArtifact(id=job.id, job_id=job.id, sha256=digest, size_bytes=metadata["bytes"],
                                      frames=metadata["frames"], audio_format=audio_format, sample_rate=metadata["sample_rate"],
                                      channels=metadata["channels"], sample_width=metadata["sample_width"], created_at=now))
            job.status = "succeeded"; job.lease_token = None; job.lease_until = None
            job.result_id = job.id; job.progress = 1.0; job.updated_at = now
            _event(session, job, "succeeded", now); result = _snapshot(job); session.commit(); return result

    def fail(self, job_id: str, token: str, code: str) -> JobSnapshot:
        if code not in {"worker_error", "model_error", "invalid_output", "source_changed", "low_memory"}:
            raise ValueError("Neplatná kategorie chyby.")
        with Session(self.engine) as session:
            session.execute(text("BEGIN IMMEDIATE")); job = _load(session, job_id); now = self.clock(); _owned(job, token, now)
            if job.status != "running":
                raise JobConflict("Úloha čeká na storno.")
            job.status = "failed"; job.lease_token = None; job.lease_until = None; job.failure_code = code; job.updated_at = now
            _event(session, job, "failed", now); result = _snapshot(job); session.commit(); return result

    def recover_expired(self) -> int:
        with Session(self.engine) as session:
            session.execute(text("BEGIN IMMEDIATE")); now = self.clock()
            jobs = list(session.scalars(select(GenerationJob).where(GenerationJob.status.in_(["running", "cancel_requested"]),
                                                                     GenerationJob.lease_until <= now)))
            for job in jobs:
                cancel_unconfirmed = job.status == "cancel_requested"
                job.status = "interrupted"
                job.failure_code = "cancel_unconfirmed" if cancel_unconfirmed else None
                job.lease_token = None; job.lease_until = None; job.updated_at = now
                _event(session, job, "cancel_unconfirmed" if cancel_unconfirmed else "interrupted", now)
            session.commit(); return len(jobs)
