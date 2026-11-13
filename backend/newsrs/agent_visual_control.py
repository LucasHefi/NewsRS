"""Private durable state machine for reviewed visual-bridge actions.

Dispatch uses the guarded local manager; callers separately enforce scoped
permissions and the user's configured review policy.
"""
import json
import re
import sys
import time
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text

from newsrs import agent_visual_bridge_status
from newsrs.agent_hls_status import _dataset_tag
from newsrs.music_styles import canonical_id
from newsrs.visual_media import _scene

Action = Literal['start', 'stop']
TTL = 300
UNCERTAIN = 90
MAX_REQUESTS = 10000
MAX_OPEN = 100


class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    action: Action
    epoch: str = Field(pattern=r'^[0-9a-f]{32}$')
    scene_id: str | None = None
    expected_scene_revision: int | None = Field(default=None, ge=1, le=2147483647)
    allow_local_clients: bool | None = None
    allow_current: bool | None = None

    @field_validator('request_id', 'scene_id')
    @classmethod
    def ids(cls, value):
        return canonical_id(value) if value is not None else None

    @model_validator(mode='after')
    def shape(self):
        fields = (self.scene_id, self.expected_scene_revision, self.allow_local_clients, self.allow_current)
        if self.action == 'start':
            if any(value is None for value in fields) or self.allow_local_clients is not True:
                raise ValueError('Spuštění vyžaduje scénu, verzi a povolení místních klientů.')
        elif any(value is not None for value in fields):
            raise ValueError('Zastavení nesmí obsahovat parametry spuštění.')
        return self


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    proposal: Proposal
    policy_revision: int = Field(ge=0, le=2147483647)
    status: Literal['pending', 'approved', 'running', 'executing', 'completed', 'uncertain', 'expired', 'rejected']
    result: Literal['applied', 'changed', 'unavailable'] | None
    created_at: float = Field(ge=0, allow_inf_nan=False)
    expires_at: float = Field(ge=0, allow_inf_nan=False)
    started_at: float | None = Field(ge=0, allow_inf_nan=False)
    resolved_at: float | None = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode='after')
    def shape(self):
        if self.expires_at - self.created_at != TTL: raise ValueError('Neplatná platnost.')
        if (self.started_at is not None) != (self.status in ('running','executing','completed','uncertain')): raise ValueError('Neplatný začátek.')
        if (self.resolved_at is not None) != (self.status in ('completed','uncertain','expired','rejected')): raise ValueError('Neplatné ukončení.')
        if (self.result is not None) != (self.status == 'completed'): raise ValueError('Neplatný výsledek.')
        if self.started_at is not None and self.started_at < self.created_at: raise ValueError('Neplatný čas začátku.')
        if self.resolved_at is not None and self.resolved_at < (self.started_at or self.created_at): raise ValueError('Neplatný čas ukončení.')
        return self


def _canonical(data):
    return json.dumps(data.model_dump(mode='json'), sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _view(row):
    return Review(proposal=Proposal.model_validate_json(row['input_json']), policy_revision=row['policy_revision'],
                  status=row['status'], result=row['result'], created_at=row['created_at'], expires_at=row['expires_at'],
                  started_at=row['started_at'], resolved_at=row['resolved_at'])


def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_visual_control_requests WHERE id=:id'), {'id':identifier}).mappings().one_or_none()


def _id(identifier):
    try: return canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None


def policy(session, action):
    if action not in ('start','stop'): raise HTTPException(422, 'Neplatná akce.')
    row = session.execute(text('SELECT revision,mode FROM agent_visual_control_policy WHERE action=:action'), {'action':action}).mappings().one_or_none()
    return dict(row) if row else {'revision':0, 'mode':'review'}


def expire(session):
    now = time.time()
    session.execute(text("UPDATE agent_visual_control_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"), {'now':now})
    changed = session.execute(text("UPDATE agent_visual_control_requests SET status='uncertain',resolved_at=:now WHERE status IN ('running','executing') AND started_at<=:cutoff"), {'now':now, 'cutoff':now-UNCERTAIN}).rowcount
    if changed:
        session.execute(text("UPDATE agent_visual_control_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved')"), {'now':now})


def lookup(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session)
    row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    result = _view(row); session.commit(); return result


def _check(data, session):
    if not sys.platform.startswith('linux'):
        raise HTTPException(409, 'Agentní řízení obrazového mostu je dostupné pouze na Linuxu.')
    dataset = _dataset_tag()
    sample = agent_visual_bridge_status.context()
    if sample.epoch != data.epoch or sample.status != ('stopped' if data.action == 'start' else 'running'):
        raise HTTPException(409, 'Obrazový most se změnil.')
    if data.action == 'start' and _scene(session, data.scene_id)['revision'] != data.expected_scene_revision:
        raise HTTPException(409, 'Scéna se změnila.')
    if dataset != _dataset_tag(): raise HTTPException(409, 'Datová složka se změnila.')
    return dataset


def submit(data, session):
    encoded = _canonical(data); session.execute(text('BEGIN IMMEDIATE')); expire(session)
    old = _row(session, data.request_id)
    if old:
        if old['input_json'] != encoded: raise HTTPException(409, 'Identifikátor již patří jiné žádosti.')
        result = _view(old); session.commit(); return result
    counts = session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved','running','executing') THEN 1 ELSE 0 END) opened FROM agent_visual_control_requests")).mappings().one()
    if counts['total'] >= MAX_REQUESTS or (counts['opened'] or 0) >= MAX_OPEN: raise HTTPException(409, 'Seznam žádostí je plný.')
    dataset = _check(data, session); setting = policy(session, data.action); now = time.time()
    session.execute(text('''INSERT INTO agent_visual_control_requests(id,action,input_json,dataset_tag,policy_revision,status,created_at,expires_at)
        VALUES(:id,:action,:input,:dataset,:policy,:status,:now,:expires)'''),
        {'id':data.request_id, 'action':data.action, 'input':encoded, 'dataset':dataset, 'policy':setting['revision'],
         'status':'approved' if setting['mode'] == 'direct' else 'pending', 'now':now, 'expires':now+TTL})
    result = _view(_row(session, data.request_id)); session.commit(); return result


def set_policy(action, mode, expected_revision, session):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0 <= expected_revision < 2147483647:
        raise HTTPException(422, 'Neplatné pravidlo.')
    session.execute(text('BEGIN IMMEDIATE')); old = policy(session, action)
    if old['revision'] != expected_revision: raise HTTPException(409, 'Pravidlo se změnilo.')
    if old['mode'] != mode:
        session.execute(text('''INSERT INTO agent_visual_control_policy(action,revision,mode) VALUES(:action,:revision,:mode)
            ON CONFLICT(action) DO UPDATE SET revision=:revision,mode=:mode'''), {'action':action, 'revision':old['revision']+1, 'mode':mode})
        session.execute(text("UPDATE agent_visual_control_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE action=:action AND status IN ('pending','approved')"), {'action':action, 'now':time.time()})
    result = policy(session, action); session.commit(); return result


def accept(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] == 'approved': result = _view(row); session.commit(); return result
    setting = policy(session, row['action'])
    if row['status'] != 'pending' or setting['mode'] != 'review' or setting['revision'] != row['policy_revision']:
        raise HTTPException(409, 'Žádost nebo pravidlo se změnilo.')
    if _check(_view(row).proposal, session) != row['dataset_tag']: raise HTTPException(409, 'Datová složka se změnila.')
    session.execute(text("UPDATE agent_visual_control_requests SET status='approved' WHERE id=:id"), {'id':identifier})
    result = _view(_row(session, identifier)); session.commit(); return result


def reject(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'): raise HTTPException(409, 'Žádost již byla zahájena.')
    if row['status'] != 'rejected':
        session.execute(text("UPDATE agent_visual_control_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"), {'id':identifier,'now':time.time()})
    result = _view(_row(session, identifier)); session.commit(); return result


def claim(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] in ('running','executing','completed','uncertain'):
        result = _view(row); session.commit(); return result, False
    setting = policy(session, row['action'])
    if row['status'] != 'approved' or setting['revision'] != row['policy_revision']:
        raise HTTPException(409, 'Žádost není schválena nebo se změnilo pravidlo.')
    if session.execute(text("SELECT 1 FROM agent_visual_control_requests WHERE status IN ('running','executing') LIMIT 1")).first():
        raise HTTPException(409, 'Jiný příkaz mostu se právě provádí.')
    if _check(_view(row).proposal, session) != row['dataset_tag']: raise HTTPException(409, 'Datová složka se změnila.')
    session.execute(text("UPDATE agent_visual_control_requests SET status='running',started_at=:now WHERE id=:id"), {'id':identifier,'now':time.time()})
    result = _view(_row(session, identifier)); session.commit(); return result, True


def take(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] != 'running': result = _view(row); session.commit(); return result, None
    session.execute(text("UPDATE agent_visual_control_requests SET status='executing' WHERE id=:id AND status='running'"), {'id':identifier})
    result, dataset = _view(_row(session, identifier)), row['dataset_tag']; session.commit(); return result, dataset


def finish(identifier, result, session):
    if result not in ('applied','changed','unavailable',None): raise ValueError('Neplatný výsledek.')
    _id(identifier); session.execute(text('BEGIN IMMEDIATE'))
    session.execute(text("UPDATE agent_visual_control_requests SET status=:status,result=:result,resolved_at=MAX(:now,started_at) WHERE id=:id AND status='executing'"),
                    {'id':identifier,'status':'uncertain' if result is None else 'completed','result':result,'now':time.time()})
    row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    result = _view(row); session.commit(); return result


def validate_backup(db):
    settings = db.execute('SELECT * FROM agent_visual_control_policy LIMIT 3').fetchall()
    rows = db.execute('SELECT * FROM agent_visual_control_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings) > 2 or len(rows) > MAX_REQUESTS: raise ValueError('Příliš mnoho žádostí.')
    policies = {}
    for row in settings:
        value = dict(row)
        if value['action'] not in ('start','stop') or type(value['revision']) is not int or not 1 <= value['revision'] <= 2147483647 or value['mode'] not in ('direct','review'):
            raise ValueError('Neplatné pravidlo.')
        policies[value['action']] = value['revision']
    if sum(row['status'] in ('pending','approved','running','executing') for row in rows) > MAX_OPEN or sum(row['status'] in ('running','executing') for row in rows) > 1:
        raise ValueError('Příliš mnoho otevřených žádostí.')
    for row in rows:
        value = _view(row)
        if (value.proposal.request_id != row['id'] or value.proposal.action != row['action'] or _canonical(value.proposal) != row['input_json']
                or value.policy_revision > policies.get(row['action'],0) or not re.fullmatch(r'[0-9a-f]{64}', row['dataset_tag'])):
            raise ValueError('Neplatná žádost.')
