"""User-controlled, recoverable agent changes to saved visual scenes."""
import json
from datetime import datetime, timezone
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id
from newsrs.visual_media import SceneInput, SceneUpdate, _scene, _create_scene_locked, _update_scene_locked

router=APIRouter(prefix='/api/v1/agent-scene-library',tags=['agent-scene-library'])
MAX_REQUESTS=100000
MAX_PENDING=100

class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)

class Policy(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    revision:int=Field(ge=0,le=2147483647)

class Proposal(SceneInput):
    model_config=ConfigDict(extra='forbid',strict=True, json_schema_extra={'required':[*SceneInput.model_fields,'request_id','expected_revision']})
    request_id:str
    expected_revision:int=Field(ge=0,le=1000000)
    _id=field_validator('request_id')(canonical_id)
    @model_validator(mode='before')
    @classmethod
    def complete(cls,value):
        if not isinstance(value,dict) or not set(SceneInput.model_fields).issubset(value): raise ValueError('Je nutné předat úplný návrh scény.')
        return value

class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    scene_id:str
    expected_revision:int=Field(ge=0,le=1000000)
    proposal:SceneInput
    before:SceneInput|None
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','accepted','rejected']
    result_revision:int|None
    created_at:str
    resolved_at:str|None
    _ids=field_validator('id','scene_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if (self.before is None)!=(self.expected_revision==0): raise ValueError('Invalid snapshot')
        if timestamp(self.created_at)!=self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at)!=self.resolved_at): raise ValueError('Invalid time')
        if self.status=='pending' and (self.result_revision is not None or self.resolved_at is not None): raise ValueError('Invalid pending request')
        if self.status=='rejected' and (self.result_revision is not None or self.resolved_at is None): raise ValueError('Invalid rejected request')
        if self.status=='accepted' and (self.result_revision!=self.expected_revision+1 or self.resolved_at is None): raise ValueError('Invalid accepted request')
        return self

def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def now():return timestamp(datetime.now(timezone.utc).isoformat())
def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_scene_library_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def require_direct(session):
    if policy(session)['mode']!='direct': raise HTTPException(409,'Přímé agentní změny scén vyžadují povolení v Nastavení. Použijte žádost o kontrolu.')
def row(session,identifier):return session.execute(text('SELECT * FROM agent_scene_library_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def view(item):
    data=dict(item); proposal_json=data.pop('proposal_json');before_json=data.pop('before_json')
    data['proposal']=json.loads(proposal_json);data['before']=json.loads(before_json) if before_json is not None else None
    result=Review.model_validate(data)
    if canonical(result.proposal.model_dump())!=proposal_json or (result.before is not None and canonical(result.before.model_dump())!=before_json):raise ValueError('Invalid snapshot')
    return result
def lookup(identifier,session):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    value=row(session,identifier)
    if not value:raise HTTPException(404,'Žádost nebyla nalezena.')
    return view(value)
def current(session,identifier,revision):
    if revision==0:
        if session.execute(text('SELECT 1 FROM visual_scenes WHERE id=:id'),{'id':identifier}).first():raise HTTPException(409,'Identifikátor scény je již použitý.')
        return None
    scene=_scene(session,identifier)
    if scene['revision']!=revision:raise HTTPException(409,'Scéna se mezitím změnila. Načtěte ji znovu.')
    from newsrs.visual_media import Item,Overlay,TextLayer
    return SceneInput(name=scene['name'],transition=scene['transition'],
        items=[Item.model_validate({k:v[k] for k in Item.model_fields}) for v in scene['items']],
        overlays=[Overlay.model_validate({k:v[k] for k in Overlay.model_fields}) for v in scene['overlays']],
        text_layers=[TextLayer.model_validate(v) for v in scene['text_layers']])
def apply(session,item):
    value=view(item);current(session,value.scene_id,value.expected_revision)
    if value.expected_revision==0: _create_scene_locked(value.proposal,value.scene_id,session,agent=True)
    else: _update_scene_locked(value.scene_id,SceneUpdate(**value.proposal.model_dump(),expected_revision=value.expected_revision),session,agent=True)
    session.execute(text("UPDATE agent_scene_library_requests SET status='accepted',result_revision=:rev,resolved_at=:time WHERE id=:id AND status='pending'"),
        {'rev':value.expected_revision+1,'time':now(),'id':value.id})
def submit(scene_id,data,session):
    canonical_id(scene_id);session.execute(text('BEGIN IMMEDIATE'))
    proposal=SceneInput.model_validate(data.model_dump(exclude={'request_id','expected_revision'}));proposal_json=canonical(proposal.model_dump())
    old=row(session,data.request_id)
    if old:
        if (old['scene_id'],old['expected_revision'],old['proposal_json'])!=(scene_id,data.expected_revision,proposal_json):raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=view(old);session.commit();return result
    before=current(session,scene_id,data.expected_revision)
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending FROM agent_scene_library_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    setting=policy(session)
    session.execute(text('''INSERT INTO agent_scene_library_requests(id,scene_id,expected_revision,proposal_json,before_json,policy_revision,status,created_at)
       VALUES(:id,:scene,:rev,:proposal,:before,:policy,'pending',:created)'''),
       {'id':data.request_id,'scene':scene_id,'rev':data.expected_revision,'proposal':proposal_json,'before':canonical(before.model_dump()) if before else None,'policy':setting['revision'],'created':now()})
    if setting['mode']=='direct':apply(session,row(session,data.request_id))
    result=view(row(session,data.request_id));session.commit();return result

@router.get('/settings')
def settings(response:Response,session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def update_settings(data:PolicyInput,session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Nastavení se změnilo; načtěte je znovu.')
    if old['mode']!=data.mode:session.execute(text('''INSERT INTO agent_scene_library_policy(id,revision,mode) VALUES(1,:rev,:mode)
        ON CONFLICT(id) DO UPDATE SET revision=:rev,mode=:mode'''),{'rev':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','accepted','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return [view(item) for item in session.execute(text('SELECT * FROM agent_scene_library_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
@router.get('/requests/{identifier}',response_model=Review)
def read_request(identifier:str,response:Response,session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)
@router.get('/requests/{identifier}/media')
def read_request_media(identifier:str,response:Response,session=Depends(session_for_request)):
    import os, stat
    from sqlalchemy import select
    from newsrs.models import VisualAsset
    from newsrs.visual_media import _directory
    session.execute(text('BEGIN'));item=lookup(identifier,session)
    ids=sorted({entry.asset_id for snapshot in (item.before,item.proposal) if snapshot is not None for entry in [*snapshot.items,*snapshot.overlays]})
    found={asset.id:asset for asset in session.scalars(select(VisualAsset).where(VisualAsset.id.in_(ids)))} if ids else {}
    response.headers['Cache-Control']='private, no-store'
    # This is a bounded metadata observation, not a content hash or playback test.
    try: directory = _directory(False)
    except HTTPException as exc: directory = None; missing_directory = exc.status_code == 404
    try:
        result = []
        for asset_id in ids:
            asset = found.get(asset_id)
            state = 'unknown'
            if asset and directory is None and missing_directory: state = 'missing'
            elif asset and directory is not None:
                try:
                    fd = os.open(asset_id + '.bin', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                    try:
                        info = os.fstat(fd)
                        state = 'present' if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077 and info.st_nlink == 1 and info.st_size == asset.size_bytes) else 'invalid'
                    finally: os.close(fd)
                except FileNotFoundError: state = 'missing'
                except OSError: state = 'unknown'
            result.append({'id':asset_id,'title':asset.title if asset else None,'media_type':asset.media_type if asset else None,'file_status':state})
        return result
    finally:
        if directory is not None: os.close(directory)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session=Depends(session_for_request)):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if not item:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':result=view(item);session.commit();return result
    setting=policy(session)
    if item['status']!='pending' or setting['mode']!='review' or setting['revision']!=item['policy_revision']:raise HTTPException(409,'Žádost nebo režim se změnily.')
    apply(session,item);result=view(row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session=Depends(session_for_request)):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if not item:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':raise HTTPException(409,'Žádost již byla provedena.')
    if item['status']=='pending':session.execute(text("UPDATE agent_scene_library_requests SET status='rejected',resolved_at=:time WHERE id=:id"),{'id':identifier,'time':now()})
    result=view(row(session,identifier));session.commit();return result

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_scene_library_policy LIMIT 2').fetchall();requests=db.execute('SELECT * FROM agent_scene_library_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(requests)>MAX_REQUESTS:raise ValueError('Too many scene requests')
    rev=0
    if settings:
        item=dict(settings[0]);rev=item['revision']
        if item['id']!=1 or type(rev) is not int or not 1<=rev<=2147483647 or item['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
    from newsrs.visual_media import Item,Overlay,TextLayer
    def revision(scene_id,sequence):
        head=db.execute('SELECT name,transition FROM visual_scene_revisions WHERE scene_id=? AND sequence=?',(scene_id,sequence)).fetchone()
        if head is None:return None
        def rows(table,model):
            keys=list(model.model_fields)
            return [{key:value[key] for key in keys} for value in db.execute(f'SELECT * FROM {table} WHERE scene_id=? AND sequence=? ORDER BY position',(scene_id,sequence))]
        return SceneInput(name=head['name'],transition=head['transition'],items=rows('visual_scene_items',Item),overlays=rows('visual_scene_overlays',Overlay),text_layers=rows('visual_scene_text_layers',TextLayer))
    for item in requests:
        result=view(item)
        if result.policy_revision>rev:raise ValueError('Future policy')
        if result.before is not None:
            prior=revision(result.scene_id,result.expected_revision)
            if prior is None and result.status=='accepted':raise ValueError('Missing previous scene revision')
            if prior is not None and prior!=result.before:raise ValueError('Scene snapshot mismatch')
        if result.status=='accepted':
            saved=revision(result.scene_id,result.result_revision)
            if saved is None or saved!=result.proposal:raise ValueError('Scene result mismatch')
            if not db.execute('SELECT 1 FROM visual_scene_agent_revisions WHERE scene_id=? AND sequence=?',(result.scene_id,result.result_revision)).fetchone():raise ValueError('Missing agent provenance')
