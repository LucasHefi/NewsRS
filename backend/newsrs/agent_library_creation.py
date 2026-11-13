"""Atomic, durable and replayable creations of styles and sets by agents."""
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text

from newsrs import creation_sets, music_styles
from newsrs.alert_history import timestamp
from newsrs.models import CreationSetRevision, MusicStyleRevision

MAX_RECEIPTS = 100000

class Receipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    kind: str
    id: str
    operation: str
    source_id: str | None
    request: dict
    revision_id: str
    created_at: str

def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

def _view(row):
    kind, operation, source = row['kind'], row['operation'], row['source_id']
    if kind not in ('style', 'set') or operation not in ('create', 'duplicate'):
        raise ValueError('Invalid creation receipt')
    music_styles.canonical_id(row['id']); music_styles.canonical_id(row['revision_id'])
    if source is not None: music_styles.canonical_id(source)
    if (operation == 'create') != (source is None): raise ValueError('Invalid source')
    request = json.loads(row['request_json'])
    model = (music_styles.StyleCreate if kind == 'style' else creation_sets.SetCreate) if operation == 'create' else (music_styles.StyleDuplicate if kind == 'style' else creation_sets.SetDuplicate)
    parsed = model.model_validate(request)
    if parsed.id != row['id'] or _canonical(parsed.model_dump()) != row['request_json']:
        raise ValueError('Invalid request')
    if timestamp(row['created_at']) != row['created_at']: raise ValueError('Invalid timestamp')
    return Receipt(kind=kind, id=row['id'], operation=operation, source_id=source, request=request, revision_id=row['revision_id'], created_at=row['created_at'])

def _row(session, kind, identifier):
    return session.execute(text('SELECT * FROM agent_library_creations WHERE kind=:kind AND id=:id'), {'kind':kind, 'id':identifier}).mappings().one_or_none()

def lookup(kind, identifier, session):
    try: music_styles.canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    row = _row(session, kind, identifier)
    if row is None: raise HTTPException(404, 'Potvrzení nebylo nalezeno.')
    return _view(row)

def create(kind, operation, data, source_id, session):
    session.execute(text('BEGIN IMMEDIATE'))
    request_json = _canonical(data.model_dump())
    previous = _row(session, kind, data.id)
    if previous:
        if (previous['operation'], previous['source_id'], previous['request_json']) != (operation, source_id, request_json):
            raise HTTPException(409, 'Identifikátor již patří jinému požadavku.')
        receipt = _view(previous); session.commit(); return receipt
    if session.execute(text('SELECT count(*) FROM agent_library_creations')).scalar_one() >= MAX_RECEIPTS:
        raise HTTPException(409, 'Historie požadavků je plná.')
    lib = music_styles if kind == 'style' else creation_sets
    content_type = music_styles.StyleContent if kind == 'style' else creation_sets.SetContent
    if operation == 'create':
        content = content_type.model_validate(data.model_dump(exclude={'id'}))
    else:
        current = lib._current(session, source_id)
        if current.id != data.expected_revision_id: raise HTTPException(409, 'Zdroj se mezitím změnil. Načtěte jej znovu.')
        content = content_type.model_validate({**{key:getattr(current, key) for key in content_type.model_fields}, 'name':data.name, 'enabled':True})
    revision = lib._new(session, data.id, content)
    session.execute(text('INSERT INTO agent_library_creations(kind,id,operation,source_id,request_json,revision_id,created_at) VALUES(:kind,:id,:operation,:source,:request,:revision,:created)'),
                    {'kind':kind,'id':data.id,'operation':operation,'source':source_id,'request':request_json,'revision':revision.id,'created':timestamp(datetime.now(timezone.utc).isoformat())})
    receipt = _view(_row(session, kind, data.id)); session.commit(); return receipt

def validate_backup(db):
    rows = db.execute('SELECT * FROM agent_library_creations LIMIT ?', (MAX_RECEIPTS + 1,)).fetchall()
    if len(rows) > MAX_RECEIPTS: raise ValueError('Too many receipts')
    for row in rows:
        receipt = _view(row)
        table, parent = ('music_style_revisions', 'style_id') if receipt.kind == 'style' else ('creation_set_revisions', 'set_id')
        revision = db.execute(f'SELECT * FROM {table} WHERE id=?', (receipt.revision_id,)).fetchone()
        if revision is None or revision[parent] != receipt.id or revision['sequence'] != 1:
            raise ValueError('Missing creation revision')
        if receipt.operation == 'duplicate':
            source = db.execute(f'SELECT * FROM {table} WHERE id=?', (receipt.request['expected_revision_id'],)).fetchone()
            if source is None or source[parent] != receipt.source_id: raise ValueError('Missing source revision')
            keys = (music_styles.StyleContent if receipt.kind == 'style' else creation_sets.SetContent).model_fields
            expected = {key: source[key] for key in keys}; expected.update(name=receipt.request['name'], enabled=True)
        else:
            expected = {key:value for key,value in receipt.request.items() if key != 'id'}
        if any(revision[key] != value for key, value in expected.items()): raise ValueError('Creation content mismatch')
