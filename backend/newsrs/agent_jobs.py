"""Version-fenced agent controls for the existing verified music queue."""
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.job_queue import JobConflict, JobNotFound, JobQueue
from newsrs.models import GenerationJob, GenerationJobEvent, GenerationJobAgentEvent
from newsrs.music_api import MusicRequest, RetryRequest, _create_job, _retry_job, supported_jobs

Status = Literal['queued', 'running', 'cancel_requested', 'interrupted', 'failed', 'cancelled', 'succeeded']
CancelableStatus = Literal['queued', 'running', 'cancel_requested', 'cancelled']


class AgentJobCreation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    job_id: str
    status: Status
    created: bool
    worker_started: bool
    worker_mode: Literal['local', 'external']


class AgentJobRetryResult(AgentJobCreation):
    parent_job_id: str


class AgentJobContext(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    job_id: str
    status: Status
    sequence: int = Field(ge=1, lt=2**31)


class AgentJobRetry(RetryRequest):
    expected_status: Literal['interrupted', 'failed']
    expected_sequence: int = Field(ge=1, lt=2**31)


class AgentJobCancel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_status: CancelableStatus
    expected_sequence: int = Field(ge=1, lt=2**31 - 1)


class AgentJobCancelRequest(AgentJobCancel):
    job_id: str


class AgentJobCancellation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    job_id: str
    status: CancelableStatus
    sequence: int = Field(ge=1, lt=2**31)
    changed: bool


class AgentJobEvent(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    job_id: str
    sequence: int = Field(ge=1, lt=2**31)
    event: str
    agent_origin: bool


class AgentJobCancellationReceipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_key: str
    job_id: str
    expected_status: CancelableStatus
    expected_sequence: int = Field(ge=1, lt=2**31 - 1)
    result_status: Literal['cancel_requested', 'cancelled']
    result_sequence: int = Field(ge=1, lt=2**31)
    changed: bool

    @field_validator('request_key', 'job_id')
    @classmethod
    def canonical_id(cls, value):
        if str(UUID(value)) != value:
            raise ValueError('Invalid identifier')
        return value

    @model_validator(mode='after')
    def consistent(self):
        expected = {'queued': ('cancelled', True), 'running': ('cancel_requested', True),
                    'cancel_requested': ('cancel_requested', False), 'cancelled': ('cancelled', False)}
        if (self.result_status, self.changed) != expected[self.expected_status] or self.result_sequence != self.expected_sequence + int(self.changed):
            raise ValueError('Invalid cancellation receipt')
        return self


def create(data: MusicRequest, session: Session) -> AgentJobCreation:
    return AgentJobCreation.model_validate(_create_job(data, session, agent=True))


def context(job_id: str, session: Session) -> AgentJobContext:
    session.execute(text('BEGIN'))
    job = session.scalar(select(GenerationJob).where(GenerationJob.id == job_id, supported_jobs()))
    if job is None:
        raise HTTPException(404, 'Hudební úloha nebyla nalezena.')
    sequence = session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id == job.id))
    if type(sequence) is not int or not 1 <= sequence < 2**31:
        raise HTTPException(409, 'Historie hudební úlohy není dostupná.')
    return AgentJobContext(job_id=job.id, status=job.status, sequence=sequence)


def event(job_id: str, sequence: int, session: Session) -> AgentJobEvent:
    # Read the supported-job boundary and event in one snapshot. Agent origin
    # identifies the interface, not the particular caller or request.
    session.execute(text('BEGIN'))
    row = session.execute(select(GenerationJobEvent.event, GenerationJobAgentEvent.event_id)
        .join(GenerationJob, GenerationJob.id == GenerationJobEvent.job_id)
        .outerjoin(GenerationJobAgentEvent, GenerationJobAgentEvent.event_id == GenerationJobEvent.id)
        .where(GenerationJob.id == job_id, supported_jobs(), GenerationJobEvent.sequence == sequence)).one_or_none()
    if row is None:
        raise HTTPException(404, 'Událost hudební úlohy nebyla nalezena.')
    return AgentJobEvent(job_id=job_id, sequence=sequence, event=row[0], agent_origin=row[1] is not None)


def retry(job_id: str, data: AgentJobRetry, session: Session) -> AgentJobRetryResult:
    current = context(job_id, session)
    if (current.status, current.sequence) != (data.expected_status, data.expected_sequence):
        raise HTTPException(409, 'Stav úlohy se změnil; načtěte jej znovu.')
    result = _retry_job(job_id, RetryRequest(request_key=data.request_key), session, agent=True,
                        expected_parent=(data.expected_status, data.expected_sequence))
    return AgentJobRetryResult.model_validate({**result, 'parent_job_id': job_id})


def cancel(job_id: str, data: AgentJobCancel) -> AgentJobCancellation:
    engine = create_sqlite_engine(default_database_path())
    try:
        try:
            job, changed = JobQueue(engine).cancel_agent(job_id, data.expected_sequence, data.expected_status)
        except JobNotFound:
            raise HTTPException(404, 'Hudební úloha nebyla nalezena.') from None
        except (JobConflict, ValueError) as exc:
            raise HTTPException(409, str(exc)) from None
    finally:
        engine.dispose()
    return AgentJobCancellation(job_id=job.id, status=job.status,
                                sequence=data.expected_sequence + int(changed), changed=changed)


def cancel_recoverable(request_key: str, job_id: str, data: AgentJobCancel) -> AgentJobCancellationReceipt:
    engine = create_sqlite_engine(default_database_path())
    try:
        try:
            result = JobQueue(engine).cancel_agent_recoverable(request_key, job_id, data.expected_sequence, data.expected_status)
        except JobNotFound:
            raise HTTPException(404, 'Hudební úloha nebyla nalezena.') from None
        except (JobConflict, ValueError) as exc:
            raise HTTPException(409, str(exc)) from None
    finally:
        engine.dispose()
    return AgentJobCancellationReceipt.model_validate(result)


def cancellation_receipt(request_key: str, session: Session) -> AgentJobCancellationReceipt:
    session.execute(text('BEGIN'))
    row = session.execute(text('SELECT * FROM agent_job_cancellations WHERE request_key=:key'), {'key': request_key}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, 'Potvrzení storna nebylo nalezeno.')
    try:
        return validate_cancellation_row(session, row)
    except (TypeError, ValueError, KeyError):
        raise HTTPException(409, 'Potvrzení storna nebo navazující událost nejsou platné.') from None


def validate_cancellation_row(session: Session, row) -> AgentJobCancellationReceipt:
    """Validate the immutable receipt against its event in the same snapshot."""
    values = dict(row)
    if type(values['changed']) is not int or values['changed'] not in (0, 1):
        raise ValueError('Invalid changed flag')
    values['changed'] = bool(values['changed'])
    receipt = AgentJobCancellationReceipt.model_validate(values)
    event = session.execute(select(GenerationJobEvent.event, GenerationJobAgentEvent.event_id)
        .outerjoin(GenerationJobAgentEvent, GenerationJobAgentEvent.event_id == GenerationJobEvent.id)
        .where(GenerationJobEvent.job_id == receipt.job_id, GenerationJobEvent.sequence == receipt.result_sequence)).one_or_none()
    if not event or event.event != receipt.result_status or (receipt.changed and event.event_id is None):
        raise ValueError('Invalid cancellation event')
    if receipt.changed:
        previous = session.scalar(select(GenerationJobEvent.event).where(
            GenerationJobEvent.job_id == receipt.job_id, GenerationJobEvent.sequence == receipt.expected_sequence))
        if previous != {'queued': 'queued', 'running': 'started'}[receipt.expected_status]:
            raise ValueError('Invalid cancellation predecessor')
    return receipt


def validate_cancellation_backup(db):
    rows = db.execute('SELECT * FROM agent_job_cancellations LIMIT 100001').fetchall()
    if len(rows) > 100000:
        raise ValueError('Too many cancellation receipts')
    for row in rows:
        values = dict(row)
        if values['changed'] not in (0, 1):
            raise ValueError('Invalid changed flag')
        values['changed'] = bool(values['changed'])
        receipt = AgentJobCancellationReceipt.model_validate(values)
        event = db.execute('''SELECT e.event, a.event_id FROM generation_job_events e
            LEFT JOIN generation_job_agent_events a ON a.event_id=e.id
            WHERE e.job_id=? AND e.sequence=?''', (receipt.job_id, receipt.result_sequence)).fetchone()
        if not event or event['event'] != receipt.result_status or (receipt.changed and event['event_id'] is None):
            raise ValueError('Invalid cancellation event')
        if receipt.changed:
            previous = db.execute('SELECT event FROM generation_job_events WHERE job_id=? AND sequence=?',
                                  (receipt.job_id, receipt.expected_sequence)).fetchone()
            if not previous or previous['event'] != {'queued': 'queued', 'running': 'started'}[receipt.expected_status]:
                raise ValueError('Invalid cancellation predecessor')
