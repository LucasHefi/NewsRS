"""Durable review and one-shot claims for OBS scene creation."""
from datetime import datetime, timedelta, timezone
from hmac import compare_digest
import json
import re
import threading
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_obs_scene_create as create
from newsrs.agent_obs_vst_control import _dataset, _id
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.obs_scene import SceneObservation

router = APIRouter(prefix='/api/v1/agent-obs-scene-create', tags=['agent-obs-scene-create'])
TTL = 300
MAX_REQUESTS = 10000
MAX_OPEN = 100
_guard = threading.Lock()
_prepared = {}


class Snapshot(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    scene_name: str = Field(min_length=1, max_length=500)
    playlist_entries: int | None = Field(default=None, ge=0, le=1000)
    page_port: int = Field(ge=1, le=65535)
    audio_port: int | None = Field(default=None, ge=1, le=65535)
    observation: SceneObservation


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    proposal: create.Proposal
    snapshot: Snapshot
    policy_revision: int = Field(ge=1, le=2147483647)
    status: Literal['pending','approved','rejected','expired','running','completed','uncertain']
    result: Literal['created','already_exists','unsupported','audio_unsupported','scene_rejected','input_rejected','audio_rejected','conflict'] | None
    created_at: str
    expires_at: str
    started_at: str | None
    resolved_at: str | None

    @model_validator(mode='after')
    def consistent(self):
        for value in (self.created_at, self.expires_at, self.started_at, self.resolved_at):
            if value is not None and timestamp(value) != value:
                raise ValueError('Invalid timestamp')
        created = datetime.fromisoformat(self.created_at.replace('Z','+00:00'))
        expires = datetime.fromisoformat(self.expires_at.replace('Z','+00:00'))
        if not 0 < (expires - created).total_seconds() <= TTL:
            raise ValueError('Invalid expiry')
        if (self.started_at is not None) != (self.status in ('running','completed','uncertain')):
            raise ValueError('Invalid start')
        if (self.resolved_at is not None) != (self.status in ('rejected','expired','completed','uncertain')):
            raise ValueError('Invalid resolution')
        if (self.result is not None) != (self.status == 'completed'):
            raise ValueError('Invalid result')
        if self.proposal.include_playlist_audio != (self.snapshot.playlist_entries is not None):
            raise ValueError('Invalid playlist snapshot')
        if not self.proposal.include_playlist_audio and self.snapshot.audio_port is not None:
            raise ValueError('Unexpected audio port')
        if self.proposal.audio_kind in ('hls','live') and self.snapshot.audio_port is None:
            raise ValueError('Missing audio port')
        return self


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['direct','review']
    expected_revision: int = Field(ge=0, lt=2147483647)


def _now():
    return timestamp(datetime.now(timezone.utc).isoformat())


def _canonical(value):
    return json.dumps(value.model_dump(mode='json'), sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_obs_scene_create_requests WHERE id=:id'), {'id':identifier}).mappings().one_or_none()


def _view(row):
    return Review(proposal=json.loads(row['proposal_json']), snapshot=json.loads(row['snapshot_json']),
                  policy_revision=row['policy_revision'], status=row['status'], result=row['result'],
                  created_at=row['created_at'], expires_at=row['expires_at'], started_at=row['started_at'], resolved_at=row['resolved_at'])


def policy(session):
    row = session.execute(text('SELECT revision,mode FROM agent_obs_scene_create_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0, 'mode':'review'}


def _expire(session):
    now = datetime.now(timezone.utc)
    session.execute(text("UPDATE agent_obs_scene_create_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"), {'now':timestamp(now.isoformat())})
    session.execute(text("UPDATE agent_obs_scene_create_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),
                    {'now':timestamp(now.isoformat()), 'cutoff':timestamp((now-timedelta(seconds=50)).isoformat())})


def lookup(identifier, session):
    _id(identifier)
    session.execute(text('BEGIN IMMEDIATE'))
    _expire(session)
    row = _row(session, identifier)
    if row is None:
        raise HTTPException(404, 'Žádost nebyla nalezena.')
    value = _view(row)
    session.commit()
    return value


async def submit(proposal: create.Proposal, session: Session):
    encoded = _canonical(proposal)
    session.execute(text('BEGIN IMMEDIATE'))
    _expire(session)
    old = _row(session, proposal.request_id)
    if old is not None:
        if old['proposal_json'] != encoded:
            raise HTTPException(409, 'Identifikátor již patří jiné žádosti.')
        result = _view(old)
        session.commit()
        return result
    session.commit()
    prepared = await create.prepare(proposal, session)
    if not isinstance(prepared, create.Prepared):
        raise HTTPException(409, 'Scénu nyní nelze připravit: ' + prepared['outcome'])
    snapshot = Snapshot(scene_name=prepared.scene_name,
        playlist_entries=None if prepared.playlist is None else len(prepared.playlist['ids']),
        page_port=prepared.page_port, audio_port=prepared.audio_port, observation=prepared.observation)
    snapshot_json = _canonical(snapshot)
    session.execute(text('BEGIN IMMEDIATE'))
    _expire(session)
    if not compare_digest(prepared.dataset, _dataset(session)):
        raise HTTPException(409, 'Datová sada se změnila.')
    old = _row(session, proposal.request_id)
    if old is not None:
        if old['proposal_json'] != encoded:
            raise HTTPException(409, 'Identifikátor již patří jiné žádosti.')
        result = _view(old)
        session.commit()
        return result
    counts = session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved','running') THEN 1 ELSE 0 END) opened FROM agent_obs_scene_create_requests")).mappings().one()
    if counts['total'] >= MAX_REQUESTS or (counts['opened'] or 0) >= MAX_OPEN:
        raise HTTPException(409, 'Seznam žádostí je plný.')
    setting = policy(session)
    if setting['revision'] == 0:
        session.execute(text("INSERT INTO agent_obs_scene_create_policy(id,revision,mode) VALUES(1,1,'review')"))
        setting = {'revision':1,'mode':'review'}
    now = datetime.now(timezone.utc)
    config = prepared.configuration.hex()
    session.execute(text('''INSERT INTO agent_obs_scene_create_requests(id,proposal_json,snapshot_json,configuration_hash,policy_revision,status,created_at,expires_at)
        VALUES(:id,:proposal,:snapshot,:configuration,:policy,:status,:created,:expires)'''),
        {'id':proposal.request_id,'proposal':encoded,'snapshot':snapshot_json,'configuration':config,'policy':setting['revision'],
         'status':'pending' if setting['mode']=='review' else 'approved', 'created':timestamp(now.isoformat()),
         'expires':timestamp((now+timedelta(seconds=TTL)).isoformat())})
    with _guard:
        for key in [key for key,value in _prepared.items() if value['deadline'] <= time.monotonic()]:
            del _prepared[key]
        if len(_prepared) >= MAX_OPEN:
            raise HTTPException(409, 'Seznam náhledů je plný.')
        _prepared[proposal.request_id] = {'prepared':prepared,'snapshot':snapshot_json,'policy':setting['revision'],'deadline':time.monotonic()+TTL}
    value = _view(_row(session, proposal.request_id))
    session.commit()
    return value


def claim(identifier, session):
    _id(identifier)
    session.execute(text('BEGIN IMMEDIATE'))
    _expire(session)
    row = _row(session, identifier)
    if row is None:
        raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] in ('running','completed','uncertain'):
        result = _view(row)
        session.commit()
        return result, None
    if row['status'] != 'approved' or row['policy_revision'] != policy(session)['revision'] or row['expires_at'] <= _now():
        raise HTTPException(409, 'Žádost nebyla schválena, vypršela nebo se změnilo pravidlo.')
    with _guard:
        item = _prepared.get(identifier)
        if (not item or item['deadline'] <= time.monotonic() or item['snapshot'] != row['snapshot_json'] or
            item['policy'] != row['policy_revision'] or _canonical(item['prepared'].proposal) != row['proposal_json'] or
            item['prepared'].configuration.hex() != row['configuration_hash'] or not compare_digest(item['prepared'].dataset, _dataset(session))):
            raise HTTPException(409, 'Podklad žádosti se změnil nebo vypršel.')
    session.execute(text("UPDATE agent_obs_scene_create_requests SET status='running',started_at=:now WHERE id=:id"), {'id':identifier,'now':_now()})
    result = _view(_row(session, identifier))
    session.commit()
    return result, item['prepared']


def finish(identifier, outcome, session):
    allowed = ('created','already_exists','unsupported','audio_unsupported','scene_rejected','input_rejected','audio_rejected','conflict')
    if outcome == 'unknown':
        outcome = None
    if outcome is not None and outcome not in allowed:
        raise ValueError('Invalid result')
    session.execute(text('BEGIN IMMEDIATE'))
    session.execute(text("UPDATE agent_obs_scene_create_requests SET status=:status,result=:result,resolved_at=:now WHERE id=:id AND status='running'"),
                    {'status':'uncertain' if outcome is None else 'completed','result':outcome,'now':_now(),'id':identifier})
    row = _row(session, identifier)
    if row is None:
        raise HTTPException(404, 'Žádost nebyla nalezena.')
    result = _view(row)
    session.commit()
    with _guard:
        _prepared.pop(identifier, None)
    return result


def validate_backup(db):
    policies = db.execute('SELECT * FROM agent_obs_scene_create_policy LIMIT 2').fetchall()
    rows = db.execute('SELECT * FROM agent_obs_scene_create_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(policies) > 1 or len(rows) > MAX_REQUESTS or sum(row['status'] in ('pending','approved','running') for row in rows) > MAX_OPEN:
        raise ValueError('Invalid request count')
    revision = 0
    if policies:
        value = dict(policies[0])
        revision = value['revision']
        if value['id'] != 1 or type(revision) is not int or not 1 <= revision <= 2147483647 or value['mode'] not in ('review','direct'):
            raise ValueError('Invalid policy')
    for row in rows:
        item = _view(row)
        if (item.proposal.request_id != row['id'] or _canonical(item.proposal) != row['proposal_json'] or
            _canonical(item.snapshot) != row['snapshot_json'] or item.policy_revision > revision or
            not re.fullmatch(r'[0-9a-f]{64}', row['configuration_hash'])):
            raise ValueError('Invalid request')


@router.get('/settings')
def read_settings(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return policy(session)


@router.put('/settings')
def update_settings(data: PolicyInput, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    old = policy(session)
    if old['revision'] != data.expected_revision:
        raise HTTPException(409, 'Pravidlo se změnilo.')
    if old['mode'] != data.mode:
        session.execute(text('''INSERT INTO agent_obs_scene_create_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''), {'revision':old['revision']+1,'mode':data.mode})
    value = policy(session)
    session.commit()
    return value


@router.get('/requests', response_model=list[Review])
def list_requests(response: Response, status: Literal['pending','approved','rejected','expired','running','completed','uncertain']='pending',
                  limit: int=Query(default=100,ge=1,le=100), session: Session=Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    _expire(session)
    result = [_view(row) for row in session.execute(text('SELECT * FROM agent_obs_scene_create_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'), {'status':status,'limit':limit}).mappings()]
    session.commit()
    return result


@router.get('/requests/{identifier}', response_model=Review)
def local_request(identifier: str, response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return lookup(identifier, session)


@router.post('/requests/{identifier}/accept', response_model=Review)
def accept(identifier: str, session: Session=Depends(session_for_request)):
    _id(identifier)
    session.execute(text('BEGIN IMMEDIATE'))
    _expire(session)
    row = _row(session, identifier)
    if row is None:
        raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] == 'approved':
        value = _view(row)
        session.commit()
        return value
    setting = policy(session)
    if row['status'] != 'pending' or setting['mode'] != 'review' or row['policy_revision'] != setting['revision'] or row['expires_at'] <= _now():
        raise HTTPException(409, 'Žádost vypršela nebo se změnilo pravidlo.')
    session.execute(text("UPDATE agent_obs_scene_create_requests SET status='approved' WHERE id=:id"), {'id':identifier})
    value = _view(_row(session, identifier))
    session.commit()
    return value


@router.post('/requests/{identifier}/reject', response_model=Review)
def reject(identifier: str, session: Session=Depends(session_for_request)):
    _id(identifier)
    session.execute(text('BEGIN IMMEDIATE'))
    _expire(session)
    row = _row(session, identifier)
    if row is None:
        raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):
        raise HTTPException(409, 'Žádost již byla zahájena.')
    if row['status'] != 'rejected':
        session.execute(text("UPDATE agent_obs_scene_create_requests SET status='rejected',resolved_at=:now WHERE id=:id"), {'id':identifier,'now':_now()})
    value = _view(_row(session, identifier))
    session.commit()
    return value
