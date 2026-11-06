"""Version-fenced agent controls for the existing verified music queue."""
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.job_queue import JobConflict, JobNotFound, JobQueue
from newsrs.models import GenerationJob, GenerationJobEvent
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


class AgentJobCancellation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    job_id: str
    status: CancelableStatus
    sequence: int = Field(ge=1, lt=2**31)
    changed: bool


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
