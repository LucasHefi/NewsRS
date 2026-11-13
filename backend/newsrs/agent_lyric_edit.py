"""Recoverable, version-fenced agent edits of a lyric draft."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.agent_lyrics import AgentLyricEdit, canonical_uuid
from newsrs.alert_history import timestamp
from newsrs.lyrics import _current, _document
from newsrs.models import LyricAgentRevision, LyricRevision


class EditRequest(AgentLyricEdit):
    request_id: str = Field(min_length=36, max_length=36)
    _request_id = field_validator('request_id')(canonical_uuid)


class EditReceipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    document_id: str
    expected_revision_id: str
    result_revision_id: str
    status: Literal['draft', 'approved']
    changed: bool
    created_at: str
    _ids = field_validator('request_id', 'document_id', 'expected_revision_id', 'result_revision_id')(canonical_uuid)

    @model_validator(mode='after')
    def coherent(self):
        if timestamp(self.created_at) != self.created_at:
            raise ValueError('Invalid receipt timestamp')
        if self.changed:
            if self.result_revision_id == self.expected_revision_id or self.status != 'draft':
                raise ValueError('Invalid changed result')
        elif self.result_revision_id != self.expected_revision_id:
            raise ValueError('Invalid unchanged result')
        return self


def _receipt(row):
    return EditReceipt(request_id=row['request_id'], document_id=row['document_id'],
                       expected_revision_id=row['expected_revision_id'], result_revision_id=row['result_revision_id'],
                       status=row['result_status'], changed=bool(row['changed']), created_at=row['created_at'])


def get(request_id: str, session: Session) -> EditReceipt:
    canonical_uuid(request_id)
    row = session.execute(text('SELECT * FROM agent_lyric_edit_receipts WHERE request_id=:id'), {'id': request_id}).mappings().first()
    if row is None:
        raise HTTPException(404, 'Potvrzení úpravy textu nebylo nalezeno.')
    return _receipt(row)


def edit(document_id: str, data: EditRequest, session: Session) -> EditReceipt:
    canonical_uuid(document_id)
    session.execute(text('BEGIN IMMEDIATE'))
    old = session.execute(text('SELECT * FROM agent_lyric_edit_receipts WHERE request_id=:id'), {'id': data.request_id}).mappings().first()
    if old is not None:
        if (old['document_id'], old['expected_revision_id'], old['title'], old['body']) != (document_id, data.expected_revision_id, data.title, data.body):
            raise HTTPException(409, 'Identifikátor požadavku již patří jiné úpravě.')
        result = _receipt(old)
        session.rollback()
        return result
    document = _document(session, document_id)
    current = _current(session, document.id)
    if current.id != data.expected_revision_id:
        raise HTTPException(409, 'Text mezitím někdo změnil. Načtěte jej znovu.')
    changed = (data.title, data.body) != (current.title, current.body)
    result = current
    if changed:
        result = LyricRevision(document_id=document.id, sequence=current.sequence + 1,
                               title=data.title, body=data.body, status='draft')
        session.add(result)
        session.flush()
        session.add(LyricAgentRevision(revision_id=result.id, operation='edit'))
        session.flush()
    receipt = EditReceipt(request_id=data.request_id, document_id=document_id, expected_revision_id=current.id,
                          result_revision_id=result.id, status=result.status, changed=changed,
                          created_at=timestamp(datetime.now(timezone.utc).isoformat()))
    session.execute(text('''INSERT INTO agent_lyric_edit_receipts
        (request_id,document_id,expected_revision_id,result_revision_id,title,body,result_status,changed,created_at)
        VALUES (:request_id,:document_id,:expected_revision_id,:result_revision_id,:title,:body,:status,:changed,:created_at)'''),
        {**receipt.model_dump(), 'title':data.title, 'body':data.body, 'changed':int(changed)})
    session.commit()
    return receipt


def validate_backup(db):
    for row in db.execute('SELECT * FROM agent_lyric_edit_receipts'):
        receipt = _receipt(row)
        if timestamp(receipt.created_at) != receipt.created_at:
            raise ValueError('Invalid time')
        proposal = EditRequest(request_id=receipt.request_id, expected_revision_id=receipt.expected_revision_id,
                               title=row['title'], body=row['body'])
        if (proposal.title, proposal.body) != (row['title'], row['body']):
            raise ValueError('Noncanonical content')
        before = db.execute('SELECT document_id,sequence,title,body FROM lyric_revisions WHERE id=?', (receipt.expected_revision_id,)).fetchone()
        after = db.execute('SELECT document_id,sequence,title,body,status FROM lyric_revisions WHERE id=?', (receipt.result_revision_id,)).fetchone()
        if not before or not after or before['document_id'] != receipt.document_id or after['document_id'] != receipt.document_id:
            raise ValueError('Invalid document')
        if (after['title'],after['body'],after['status']) != (row['title'],row['body'],receipt.status):
            raise ValueError('Invalid result')
        if receipt.changed:
            if after['sequence'] != before['sequence'] + 1 or (before['title'],before['body']) == (row['title'],row['body']):
                raise ValueError('Invalid revision')
            marker = db.execute("SELECT 1 FROM lyric_agent_revisions WHERE revision_id=? AND operation='edit'", (receipt.result_revision_id,)).fetchone()
            if not marker: raise ValueError('Missing provenance')
        elif receipt.result_revision_id != receipt.expected_revision_id:
            raise ValueError('Invalid unchanged result')
