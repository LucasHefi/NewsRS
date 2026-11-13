"""Version-fenced, recoverable agent changes to prompt metadata."""
from datetime import datetime, timezone
from uuid import UUID
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.alert_history import timestamp
from newsrs.models import PromptTemplate, PromptRevision
from newsrs.music_styles import canonical_id
from newsrs.prompts import clean_text, current_revision, get_template

MAX_RECEIPTS = 100000


class MetadataInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str = Field(min_length=36, max_length=36)
    expected_revision_id: str = Field(min_length=36, max_length=36)
    expected_version: int = Field(ge=0, lt=2147483647)
    name: str = Field(min_length=1, max_length=160)
    enabled: bool
    _ids = field_validator('request_id', 'expected_revision_id')(canonical_id)
    _name = field_validator('name')(clean_text)


class MetadataContext(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    prompt_id: str
    revision_id: str
    version: int = Field(ge=0, le=2147483647)
    name: str
    enabled: bool


class Receipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    prompt_id: str
    expected_revision_id: str
    expected_version: int
    name: str
    enabled: bool
    result_version: int
    created_at: str


def _version(session, prompt_id):
    value = session.execute(text('SELECT version FROM prompt_metadata_versions WHERE prompt_id=:id'), {'id':prompt_id}).scalar_one_or_none()
    return value or 0


def context(prompt_id: str, session: Session):
    session.execute(text('BEGIN'))
    template = get_template(session, prompt_id)
    return MetadataContext(prompt_id=template.id, revision_id=current_revision(session, prompt_id).id,
                           version=_version(session, prompt_id), name=template.name, enabled=template.enabled)


def _row(session, request_id):
    return session.execute(text('SELECT * FROM agent_prompt_metadata_requests WHERE id=:id'), {'id':request_id}).mappings().one_or_none()


def _view(row):
    item = dict(row)
    if type(item['enabled']) is not int or item['enabled'] not in (0,1): raise ValueError
    item['enabled'] = bool(item['enabled'])
    return Receipt.model_validate(item)


def lookup(request_id: str, session: Session):
    try: canonical_id(request_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    row = _row(session, request_id)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    return _view(row)


def update(prompt_id: str, data: MetadataInput, session: Session):
    session.execute(text('BEGIN IMMEDIATE'))
    row = _row(session, data.request_id)
    if row:
        if (row['prompt_id'], row['expected_revision_id'], row['expected_version'], row['name'], row['enabled']) != (prompt_id, data.expected_revision_id, data.expected_version, data.name, data.enabled):
            raise HTTPException(409, 'Identifikátor již patří jiné žádosti.')
        result = _view(row); session.commit(); return result
    template = get_template(session, prompt_id)
    if _version(session, prompt_id) != data.expected_version or current_revision(session, prompt_id).id != data.expected_revision_id:
        raise HTTPException(409, 'Prompt se mezitím změnil; načtěte jej znovu.')
    if session.execute(text('SELECT count(*) FROM agent_prompt_metadata_requests')).scalar_one() >= MAX_RECEIPTS:
        raise HTTPException(409, 'Historie agentních žádostí je plná.')
    changed = template.name != data.name or template.enabled != data.enabled
    template.name = data.name; template.enabled = data.enabled
    session.flush()
    result_version = _version(session, prompt_id)
    if result_version != data.expected_version + int(changed): raise HTTPException(409, 'Verzi promptu nelze ověřit.')
    session.execute(text('''INSERT INTO agent_prompt_metadata_requests(id,prompt_id,expected_revision_id,expected_version,name,enabled,result_version,created_at)
        VALUES (:id,:prompt,:revision,:expected,:name,:enabled,:result,:stamp)'''),
        {'id':data.request_id, 'prompt':prompt_id, 'revision':data.expected_revision_id, 'expected':data.expected_version,
         'name':data.name, 'enabled':int(data.enabled), 'result':result_version, 'stamp':timestamp(datetime.now(timezone.utc).isoformat())})
    result = _view(_row(session, data.request_id)); session.commit(); return result


def validate_backup(db):
    requests = db.execute('SELECT * FROM agent_prompt_metadata_requests LIMIT ?', (MAX_RECEIPTS+1,)).fetchall()
    if len(requests)>MAX_RECEIPTS: raise ValueError
    for row in db.execute('SELECT * FROM prompt_metadata_versions'):
        if str(UUID(row['prompt_id'])) != row['prompt_id'] or type(row['version']) is not int or not 1 <= row['version'] <= 2147483647: raise ValueError
    for row in requests:
        item = _view(row)
        for value in (item.id,item.prompt_id,item.expected_revision_id):
            if str(UUID(value)) != value: raise ValueError
        if clean_text(item.name) != item.name or len(item.name)>160 or not 0 <= item.expected_version < 2147483647 or item.result_version not in (item.expected_version,item.expected_version+1): raise ValueError
        if timestamp(item.created_at) != item.created_at: raise ValueError
        linked = db.execute('SELECT template_id FROM prompt_revisions WHERE id=?', (item.expected_revision_id,)).fetchone()
        current = db.execute('SELECT version FROM prompt_metadata_versions WHERE prompt_id=?', (item.prompt_id,)).fetchone()
        if not linked or linked['template_id'] != item.prompt_id or item.result_version > (current['version'] if current else 0): raise ValueError
