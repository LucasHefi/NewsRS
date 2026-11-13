"""Validated read-only agent views of feed selection and ambiguous observations."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

class StrictView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

class Observation(StrictView):
    identity_key: str
    title: str
    url: str | None
    external_id: str | None
    summary: str | None
    published_at: str | None

class Candidate(StrictView):
    id: str
    revision_id: str
    title: str
    url: str | None
    external_id: str | None
    matched_by: list[Literal['identity', 'external_id', 'url']]

class Peer(StrictView):
    title: str
    matched_by: list[Literal['identity', 'external_id', 'url', 'stored_article']]

class Peers(StrictView):
    count: int = Field(ge=1, le=1000)
    fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    items: list[Peer] = Field(max_length=5)

class Snapshot(StrictView):
    item: Observation
    candidates: list[Candidate]
    batch_peers: Peers | None = None

class Assignment(StrictView):
    article_id: str
    revision_id: str
    created_at: str
    created_article: bool

class Conflict(StrictView):
    id: str
    snapshot: Snapshot
    first_seen: str
    last_seen: str
    state: Literal['pending', 'skipped', 'assigned']
    skipped_at: str | None
    assignment: Assignment | None
    creation_available: bool | None = None

    @model_validator(mode='after')
    def coherent(self):
        if (self.state == 'assigned') != (self.assignment is not None): raise ValueError('Invalid assignment')
        if (self.state == 'skipped') != (self.skipped_at is not None): raise ValueError('Invalid state')
        if self.creation_available is not None and (self.state != 'pending' or self.snapshot.candidates): raise ValueError('Invalid availability')
        return self

class ConflictPage(StrictView):
    items: list[Conflict] = Field(max_length=50)
    next_offset: int | None = Field(ge=0, le=1000000)

from datetime import datetime

class ArticleRevision(StrictView):
    id: str
    sequence: int = Field(ge=1)
    title: str
    summary: str | None
    url: str | None
    external_id: str | None
    published_at: datetime | None
    captured_at: datetime
    inferred: bool

class ProposedArticle(StrictView):
    title: str
    summary: str | None
    url: str | None
    external_id: str | None
    published_at: str | None

class AssignmentProposal(StrictView):
    available: bool
    latest_observation: bool
    candidates_unchanged: bool
    blocked_url: bool
    blocked_external_id: bool
    result: ProposedArticle

class CandidateComparison(StrictView):
    captured: ArticleRevision
    current: ArticleRevision
    changed_since_capture: bool
    decision: Literal['selected', 'rejected', 'deferred'] | None
    decision_stale: bool
    assignment_proposal: AssignmentProposal

    @model_validator(mode='after')
    def consistent(self):
        if self.changed_since_capture != (self.captured.id != self.current.id): raise ValueError('Invalid revision status')
        if self.decision is None and self.decision_stale: raise ValueError('Invalid decision status')
        if self.assignment_proposal.available and (not self.assignment_proposal.latest_observation or not self.assignment_proposal.candidates_unchanged): raise ValueError('Invalid proposal status')
        return self
