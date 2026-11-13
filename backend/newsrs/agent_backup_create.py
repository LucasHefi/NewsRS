"""One-shot backup creation with durable, recoverable request identity."""
import sys
import time
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from newsrs.music_styles import canonical_id

MAX_REQUESTS = 10000
TIMEOUT = 24 * 60 * 60


class Request(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    _id = field_validator('request_id')(canonical_id)


class Receipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    id: str
    status: Literal['running', 'completed', 'uncertain']
    started_at: float = Field(ge=0)
    finished_at: float | None = Field(ge=0)
    _id = field_validator('id')(canonical_id)

    @model_validator(mode='after')
    def coherent(self):
        if (self.finished_at is None) != (self.status == 'running') or (self.finished_at is not None and self.finished_at < self.started_at):
            raise ValueError('Neplatný stav žádosti.')
        return self


def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_backup_creations WHERE id=:id'), {'id':identifier}).mappings().one_or_none()


def _expire(session):
    now = time.time()
    session.execute(text("UPDATE agent_backup_creations SET status='uncertain', finished_at=MAX(:now, started_at) WHERE status='running' AND started_at<=:cutoff"), {'now':now, 'cutoff':now-TIMEOUT})


def lookup(identifier, session):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE')); _expire(session)
    row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    result = Receipt.model_validate(dict(row)); session.commit(); return result


def create(data, session):
    if not sys.platform.startswith('linux'):
        raise HTTPException(501, 'Agentní vytvoření zálohy je dostupné pouze v Linuxu.')
    session.execute(text('BEGIN IMMEDIATE')); _expire(session)
    existing = _row(session, data.request_id)
    if existing:
        result = Receipt.model_validate(dict(existing)); session.commit(); return result
    if session.execute(text('SELECT count(*) FROM agent_backup_creations')).scalar_one() >= MAX_REQUESTS:
        raise HTTPException(409, 'Historie žádostí je plná.')
    if session.execute(text("SELECT 1 FROM agent_backup_creations WHERE status='running' LIMIT 1")).first():
        raise HTTPException(409, 'Jiná agentní záloha právě probíhá.')
    session.execute(text("INSERT INTO agent_backup_creations(id,status,started_at) VALUES(:id,'running',:now)"),
                    {'id':data.request_id, 'now':time.time()})
    session.commit()
    outcome = 'uncertain'
    try:
        from newsrs.backup_api import _directory
        from newsrs.backup_bundle import create_backup
        from newsrs.db import default_database_path
        create_backup(default_database_path().parent, _directory('backups') / (data.request_id + '.zip'))
        outcome = 'completed'
    except Exception:
        # A failure after publishing may leave an archive; never repeat blindly.
        pass
    session.execute(text('BEGIN IMMEDIATE')); _expire(session)
    session.execute(text("UPDATE agent_backup_creations SET status=:status,finished_at=MAX(:now,started_at) WHERE id=:id AND status='running'"),
                    {'status':outcome, 'now':time.time(), 'id':data.request_id})
    result = Receipt.model_validate(dict(_row(session, data.request_id))); session.commit(); return result


def validate_backup(db):
    rows = db.execute('SELECT * FROM agent_backup_creations LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(rows) > MAX_REQUESTS or sum(row['status'] == 'running' for row in rows) > 1:
        raise ValueError('Invalid backup creation history')
    for row in rows: Receipt.model_validate(dict(row))
