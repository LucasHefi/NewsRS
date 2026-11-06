"""Scoped track review, bound to a particular artifact and decision version."""
import stat
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.playlist import _valid_source
from newsrs.tracks import DecisionInput, _decide_track, _latest_decision, _track

Decision = Literal['approved', 'rejected', 'draft']


class TrackListItem(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    title: str
    model: str
    status: Decision
    decision_sequence: int = Field(ge=0)
    duration_seconds: float = Field(ge=0)
    created_at: str
    source_title: str
    article_title: str
    file_present: bool
    source_current: bool
    lyric_current: bool


class TrackContext(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    artifact_id: str
    sha256: str = Field(min_length=64, max_length=64, pattern=r'^[a-f0-9]{64}$')
    size_bytes: int = Field(gt=0)
    status: Decision
    sequence: int = Field(ge=0, le=1000000)
    source_current: bool
    lyric_current: bool
    file_present: bool
    # Counts are per VST3 render step, not a general audio quality test.
    # None means the ancestry could not be verified; [] means no VST3 steps.
    vst3_clipped_samples: list[Annotated[int, Field(ge=0)]] | None = Field(max_length=4)


class TrackDecisionInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    decision: Decision
    expected_sequence: int = Field(ge=0, le=1000000)
    expected_sha256: str = Field(min_length=64, max_length=64, pattern=r'^[a-f0-9]{64}$')


class TrackDecisionResult(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    artifact_id: str
    sequence: int = Field(ge=1, le=1000001)
    decision: Decision
    playlist_result: Literal['not_applicable', 'disabled', 'already_approved', 'already_present', 'full', 'added']


def context(artifact_id: str, session: Session) -> TrackContext:
    session.execute(text('BEGIN'))
    artifact, job = _track(session, artifact_id)
    last = _latest_decision(session, artifact.id)
    source_current, lyric_current = _valid_source(session, job)
    from newsrs.vst3_chain import trace
    chain = trace(session, job)
    clipped_samples = None if chain is None else [step.clipped_samples for step in chain]
    try:
        info = (default_database_path().parent / 'music-artifacts' / f'{artifact.id}.wav').lstat()
        present = stat.S_ISREG(info.st_mode) and info.st_size == artifact.size_bytes
    except OSError:
        present = False
    return TrackContext(artifact_id=artifact.id, sha256=artifact.sha256, size_bytes=artifact.size_bytes,
        status=last.decision if last else 'draft', sequence=last.sequence if last else 0,
        source_current=source_current, lyric_current=lyric_current, file_present=present,
        vst3_clipped_samples=clipped_samples)


def decide(artifact_id: str, data: TrackDecisionInput, session: Session) -> TrackDecisionResult:
    result = _decide_track(artifact_id, DecisionInput(decision=data.decision, expected_sequence=data.expected_sequence),
                           session, agent=True, expected_sha256=data.expected_sha256)
    return TrackDecisionResult(artifact_id=artifact_id, sequence=result['sequence'],
                               decision=result['decision'], playlist_result=result['playlist_result'])
