"""Approved-source, temporary and resumable agent VST3 preview audio."""
import base64
import binascii
from hashlib import sha256
import json
import os
import stat
import sys
import time
from types import SimpleNamespace
from uuid import uuid4
import wave
from typing import Literal

from fastapi import APIRouter,Depends,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import vst3_api,visual_media
from newsrs.agent_vst3_render import Proposal,Source,_input,_source
from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.models import MusicArtifact
from newsrs.music_styles import canonical_id
from newsrs.music_encoding import audio_name
from newsrs.tracks import _open_artifact

router=APIRouter(prefix='/api/v1/agent-vst3-preview',tags=['agent-vst3-preview'])
TTL=3600
TIMEOUT=1800
PREVIEW_TTL=3600
MAX_REQUESTS=10000
MAX_PENDING=100
MAX_ACTIVE=3
MAX_STORAGE=512*1024*1024
MAX_AUDIO=48000*600*4+1024*1024
CHUNK=256*1024

class Preview(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    file_identity:str=Field(pattern=r'^[0-9a-f]{64}$')
    size_bytes:int=Field(ge=1,le=MAX_AUDIO)
    frames:int=Field(ge=1,le=48000*600)
    latency_samples:int=Field(ge=0,le=480000)
    clipped_samples:int=Field(ge=0,le=48000*600*2)
    created_at:float=Field(ge=0,allow_inf_nan=False)
    expires_at:float=Field(ge=0,allow_inf_nan=False)
    @model_validator(mode='after')
    def coherent(self):
        if self.expires_at-self.created_at!=PREVIEW_TTL or self.clipped_samples>self.frames*2:raise ValueError('Invalid preview metadata')
        return self

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str;proposal:Proposal;source:Source;policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','approved','running','ready','failed','uncertain','expired','rejected']
    result:Preview|None
    error_code:Literal['preview_rejected','storage_limit']|None
    cleanup_status:Literal['none','pending','removed','retained']
    reserved_bytes:int=Field(ge=1,le=MAX_AUDIO)
    created_at:float=Field(ge=0,allow_inf_nan=False);expires_at:float=Field(ge=0,allow_inf_nan=False)
    started_at:float|None=Field(ge=0,allow_inf_nan=False);resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        p=self.proposal;s=self.source
        if (self.id,p.artifact_id,p.expected_source_sha256,p.expected_decision_sequence,p.expected_policy_revision)!=(p.request_id,s.artifact_id,s.sha256,s.decision_sequence,self.policy_revision):raise ValueError('Invalid preview source')
        frames=s.frames+p.tail_seconds*48000
        if frames>48000*600 or self.reserved_bytes!=min(MAX_AUDIO,frames*4+1024*1024):raise ValueError('Invalid preview reservation')
        if self.expires_at-self.created_at!=TTL:raise ValueError('Invalid request expiry')
        if (self.started_at is not None)!=(self.status in ('running','ready','failed','uncertain') or (self.status=='expired' and self.result is not None)):raise ValueError('Invalid start')
        if (self.resolved_at is not None)!=(self.status in ('ready','failed','uncertain','expired','rejected')):raise ValueError('Invalid resolution')
        if self.started_at is not None and not self.created_at<=self.started_at<=self.expires_at:raise ValueError('Invalid start time')
        if self.resolved_at is not None and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Invalid finish time')
        if (self.error_code is not None)!=(self.status=='failed'):raise ValueError('Invalid error')
        if self.status=='ready' and (self.result is None or self.cleanup_status!='none'):raise ValueError('Invalid ready preview')
        if self.result is not None:
            if self.status not in ('ready','expired') or self.result.frames!=frames or self.result.size_bytes>self.reserved_bytes:raise ValueError('Invalid result')
            if self.started_at is None or self.result.created_at<self.started_at or self.resolved_at is None or self.resolved_at<self.result.created_at:raise ValueError('Invalid preview time')
            if self.status=='expired' and self.cleanup_status not in ('pending','removed','retained'):raise ValueError('Invalid cleanup')
        elif self.cleanup_status!='none' or self.status=='ready':raise ValueError('Invalid cleanup state')
        return self

class Chunk(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str;offset:int=Field(ge=0,lt=MAX_AUDIO);total_bytes:int=Field(ge=1,le=MAX_AUDIO)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$');chunk_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    base64:str=Field(min_length=4,max_length=4*((CHUNK+2)//3));next_offset:int|None=Field(ge=1,lt=MAX_AUDIO)
    _id=field_validator('request_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        try:data=base64.b64decode(self.base64,validate=True)
        except (ValueError,binascii.Error):raise ValueError('Invalid bytes') from None
        end=self.offset+len(data)
        if not 1<=len(data)<=CHUNK or base64.b64encode(data).decode()!=self.base64 or sha256(data).hexdigest()!=self.chunk_sha256 or end>self.total_bytes or self.next_offset!=(end if end<self.total_bytes else None):raise ValueError('Invalid chunk')
        return self

class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct'];expected_revision:int=Field(ge=0,le=2147483647)

class CleanupPage(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    items:list[Receipt]=Field(max_length=MAX_ACTIVE)
    @model_validator(mode='after')
    def coherent(self):
        if any(item.status!='expired' or item.cleanup_status not in ('pending','retained') for item in self.items):raise ValueError('Invalid cleanup list')
        return self


def _json(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_vst3_preview_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def _row(session,identifier):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatné UUID náhledu.') from None
    return session.execute(text('SELECT * FROM agent_vst3_preview_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):
    data=dict(row);data['proposal']=json.loads(data.pop('request_json'));data['source']=json.loads(data.pop('source_json'));raw=data.pop('result_json');data['result']=json.loads(raw) if raw is not None else None
    return Receipt.model_validate(data)
def _expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_vst3_preview_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':now})
    session.execute(text("UPDATE agent_vst3_preview_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),{'now':now,'cutoff':now-TIMEOUT})
    rows=session.execute(text("SELECT id,result_json FROM agent_vst3_preview_requests WHERE status='ready'")).mappings().all()
    for row in rows:
        meta=Preview.model_validate_json(row['result_json'])
        if meta.expires_at<=now:
            session.execute(text("UPDATE agent_vst3_preview_requests SET status='expired',cleanup_status='pending' WHERE id=:id AND status='ready'"),{'id':row['id']})

def _directory(create):
    if sys.platform!='linux':raise HTTPException(501,'Agentní VST3 náhled je dostupný pouze na Linuxu.')
    root=default_database_path().parent;name=root/'vst3-previews'
    try:
        if create:
            try:os.mkdir(name,0o700)
            except FileExistsError:pass
        fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    except FileNotFoundError:raise HTTPException(404,'Složka náhledů není dostupná.') from None
    except OSError:raise HTTPException(409,'Složku náhledů nelze bezpečně otevřít.') from None
    info=os.fstat(fd)
    if info.st_uid!=os.getuid() or info.st_mode&0o077:
        os.close(fd);raise HTTPException(409,'Složka náhledů není soukromá.')
    return fd

def lookup(identifier,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result

def submit(data,session):
    encoded=_input(data);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,data.request_id)
    if row:
        if row['request_json']!=encoded:raise HTTPException(409,'UUID patří jiné žádosti.')
        result=_view(row);session.commit();return result
    setting=policy(session)
    if setting['revision']!=data.expected_policy_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    source=_source(data,session)
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status IN ('pending','approved') THEN 1 ELSE 0 END) AS pending FROM agent_vst3_preview_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    now=time.time();status='pending' if setting['mode']=='review' else 'approved';reserve=min(MAX_AUDIO,(source.frames+data.tail_seconds*48000)*4+1024*1024)
    session.execute(text('''INSERT INTO agent_vst3_preview_requests(id,request_json,source_json,policy_revision,status,cleanup_status,reserved_bytes,created_at,expires_at)
      VALUES(:id,:request,:source,:revision,:status,'none',:reserve,:now,:expires)'''),{'id':data.request_id,'request':encoded,'source':_json(source.model_dump()),'revision':setting['revision'],'status':status,'reserve':reserve,'now':now,'expires':now+TTL})
    result=_view(_row(session,data.request_id));session.commit();return result


def _sig(info):return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
def _file_identity(info):return sha256(f'{info.st_dev}:{info.st_ino}:{info.st_ctime_ns}'.encode('ascii')).hexdigest()

def _open_verified(identifier,meta):
    directory=_directory(False)
    try:
        try:fd=os.open(identifier+'.wav',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        except FileNotFoundError:raise HTTPException(404,'Soubor náhledu není dostupný.') from None
        except OSError:raise HTTPException(409,'Soubor náhledu nelze bezpečně otevřít.') from None
    finally:os.close(directory)
    try:
        before=os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_uid!=os.getuid() or before.st_mode&0o077 or before.st_nlink!=1 or before.st_size!=meta.size_bytes or _file_identity(before)!=meta.file_identity:
            raise HTTPException(409,'Soubor náhledu neodpovídá záznamu.')
        signature=_sig(before);key=(*signature,meta.sha256)
        with visual_media._cache_lock:cached=key in visual_media._verified
        if not cached:
            digest=sha256();remaining=meta.size_bytes
            while remaining:
                block=os.read(fd,min(1024*1024,remaining))
                if not block:raise HTTPException(409,'Soubor náhledu je neúplný.')
                digest.update(block);remaining-=len(block)
            if os.read(fd,1) or digest.hexdigest()!=meta.sha256 or _sig(os.fstat(fd))!=signature:raise HTTPException(409,'Soubor náhledu se změnil.')
            with visual_media._cache_lock:
                visual_media._verified[key]=None;visual_media._verified.move_to_end(key)
                while len(visual_media._verified)>128:visual_media._verified.popitem(last=False)
        return fd,signature
    except BaseException:
        os.close(fd);raise

def _cleanup_locked(session,row):
    receipt=_view(row)
    if receipt.status!='expired' or receipt.result is None:raise HTTPException(409,'Náhled ještě není určen k úklidu.')
    if receipt.cleanup_status=='removed':return receipt
    directory=None;fd=None;removed=False
    try:
        try:directory=_directory(False)
        except HTTPException as error:
            if error.status_code==404:removed=True
            else:raise
        if directory is not None:
            try:os.stat(receipt.id+'.wav',dir_fd=directory,follow_symlinks=False)
            except FileNotFoundError:removed=True
            else:
                fd,signature=_open_verified(receipt.id,receipt.result)
                info=os.stat(receipt.id+'.wav',dir_fd=directory,follow_symlinks=False)
                if _sig(info)!=signature or _sig(os.fstat(fd))!=signature:raise OSError('preview changed')
                os.unlink(receipt.id+'.wav',dir_fd=directory);os.fsync(directory);removed=True
    except (OSError,HTTPException):removed=False
    finally:
        if fd is not None:os.close(fd)
        if directory is not None:os.close(directory)
    session.execute(text('UPDATE agent_vst3_preview_requests SET cleanup_status=:status WHERE id=:id AND status=\'expired\''),{'status':'removed' if removed else 'retained','id':receipt.id})
    return _view(_row(session,receipt.id))

def cleanup(identifier,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_cleanup_locked(session,row);session.commit();return result

def list_cleanup(session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    rows=session.execute(text("SELECT * FROM agent_vst3_preview_requests WHERE status='expired' AND cleanup_status IN ('pending','retained') ORDER BY resolved_at,id LIMIT :limit"),{'limit':MAX_ACTIVE+1}).mappings().all()
    if len(rows)>MAX_ACTIVE:raise HTTPException(409,'Příliš mnoho náhledů vyžaduje kontrolu.')
    result=CleanupPage(items=[_view(row) for row in rows]);session.commit();return result

def _cleanup_expired_locked(session):
    rows=session.execute(text("SELECT * FROM agent_vst3_preview_requests WHERE status='expired' AND cleanup_status IN ('pending','retained') ORDER BY resolved_at,id LIMIT :limit"),{'limit':MAX_ACTIVE}).mappings().all()
    for row in rows:_cleanup_locked(session,row)

def execute(identifier,request,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] in ('running','ready','failed','uncertain','expired'):
        result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='approved' or row['policy_revision']!=setting['revision']:raise HTTPException(409,'Žádost nebyla schválena nebo se změnilo pravidlo.')
    receipt=_view(row);proposal=receipt.proposal
    if _source(proposal,session)!=receipt.source:raise HTTPException(409,'Zdrojová skladba se změnila.')
    _cleanup_expired_locked(session)
    capacity=session.execute(text("""SELECT count(*) AS n,COALESCE(sum(reserved_bytes),0) AS bytes FROM agent_vst3_preview_requests
        WHERE status IN ('running','ready') OR cleanup_status IN ('pending','retained')""")).mappings().one()
    if capacity['n']>=MAX_ACTIVE or capacity['bytes']+receipt.reserved_bytes>MAX_STORAGE:raise HTTPException(409,'Náhledy zabírají dostupné místo; zkontrolujte úklid.')
    directory=_directory(True)
    try:
        visual_media._space(directory,receipt.reserved_bytes)
        try:os.stat(identifier+'.wav',dir_fd=directory,follow_symlinks=False)
        except FileNotFoundError:pass
        else:raise HTTPException(409,'UUID koliduje se souborem náhledu.')
    finally:os.close(directory)
    now=time.time()
    if now<row['created_at'] or now>=row['expires_at']:raise HTTPException(409,'Čas žádosti nelze ověřit nebo žádost vypršela.')
    session.execute(text("UPDATE agent_vst3_preview_requests SET status='running',started_at=:now WHERE id=:id AND status='approved'"),{'id':identifier,'now':now});session.commit()
    response=None;fd=None;directory=None;staged_fd=None;temporary=None;linked=False;outcome='uncertain';error=None;result_meta=None
    try:
        data=vst3_api.PreviewInput(**proposal.model_dump(exclude={'request_id','expected_source_sha256','expected_policy_revision'}),confirmed=True)
        response=vst3_api._preview(data,request,session,expected_source_sha256=proposal.expected_source_sha256)
        fd=os.open(response.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK);info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_nlink!=1 or not 0<info.st_size<=receipt.reserved_bytes:raise HTTPException(409,'Náhled nelze ověřit.')
        with os.fdopen(os.dup(fd),'rb') as source_file, wave.open(source_file,'rb') as reader:
            frames=reader.getnframes()
            if (reader.getnchannels(),reader.getsampwidth(),reader.getframerate(),reader.getcomptype())!=(2,2,48000,'NONE') or frames!=receipt.source.frames+proposal.tail_seconds*48000:raise HTTPException(409,'Formát náhledu není platný.')
            left=frames
            while left:
                raw=reader.readframes(min(16384,left))
                if not raw or len(raw)%4:raise HTTPException(409,'Náhled je neúplný.')
                left-=len(raw)//4
        clipped=int(response.headers['X-NewsRS-Clipped-Samples']);latency=int(response.headers['X-NewsRS-Latency-Samples'])
        directory=_directory(True);visual_media._space(directory,info.st_size)
        temporary='.'+identifier+'.'+str(uuid4())+'.tmp'
        staged_fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
        os.lseek(fd,0,os.SEEK_SET);digest=sha256();left=info.st_size
        while left:
            block=os.read(fd,min(1024*1024,left))
            if not block:raise HTTPException(409,'Náhled je neúplný.')
            digest.update(block);visual_media._write_all(staged_fd,block);left-=len(block)
        if os.read(fd,1) or _sig(os.fstat(fd))!=_sig(info):raise HTTPException(409,'Náhled se změnil.')
        os.fsync(staged_fd);staged_info=os.fstat(staged_fd);os.close(staged_fd);staged_fd=None
        os.link(temporary,identifier+'.wav',src_dir_fd=directory,dst_dir_fd=directory,follow_symlinks=False);linked=True
        os.unlink(temporary,dir_fd=directory);temporary=None;os.fsync(directory)
        published=os.stat(identifier+'.wav',dir_fd=directory,follow_symlinks=False)
        if (published.st_dev,published.st_ino)!=(staged_info.st_dev,staged_info.st_ino) or not stat.S_ISREG(published.st_mode) or published.st_uid!=os.getuid() or published.st_mode&0o077 or published.st_nlink!=1 or published.st_size!=info.st_size:raise HTTPException(409,'Uložený náhled nelze ověřit.')
        generated=max(time.time(),now)
        result_meta=Preview(sha256=digest.hexdigest(),file_identity=_file_identity(published),size_bytes=info.st_size,frames=frames,latency_samples=latency,clipped_samples=clipped,created_at=generated,expires_at=generated+PREVIEW_TTL)
        outcome='ready'
    except HTTPException:
        session.rollback();outcome='uncertain' if linked else 'failed';error=None if linked else 'preview_rejected'
    except Exception:
        session.rollback();outcome='uncertain';error=None
    finally:
        if staged_fd is not None:os.close(staged_fd)
        if temporary is not None and directory is not None:
            try:os.unlink(temporary,dir_fd=directory)
            except OSError:pass
        if directory is not None:os.close(directory)
        if fd is not None:os.close(fd)
        if response is not None:response._temporary.cleanup()
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);current=_row(session,identifier)
    if current['status']=='running':
        if outcome=='ready':
            try:
                if _source(proposal,session)!=receipt.source:raise HTTPException(409,'Zdrojová skladba se změnila.')
            except HTTPException:outcome='uncertain';result_meta=None
        session.execute(text("UPDATE agent_vst3_preview_requests SET status=:status,result_json=:result,error_code=:error,resolved_at=:now WHERE id=:id AND status='running'"),
            {'id':identifier,'status':outcome,'result':_json(result_meta.model_dump()) if result_meta else None,'error':error,'now':max(time.time(),now,result_meta.created_at if result_meta else now)})
    result=_view(_row(session,identifier));session.commit();return result

def read_chunk(identifier,offset,length,expected_sha256,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Náhled nebyl nalezen.')
    receipt=_view(row)
    if receipt.status!='ready' or receipt.result is None:raise HTTPException(409,'Náhled není dostupný.')
    if offset>0 and expected_sha256 is None:raise HTTPException(422,'Pro další část je nutný očekávaný otisk.')
    if expected_sha256 is not None and expected_sha256!=receipt.result.sha256:raise HTTPException(409,'Otisk náhledu se změnil.')
    if offset>=receipt.result.size_bytes:raise HTTPException(416,'Rozsah není dostupný.')
    if _source(receipt.proposal,session)!=receipt.source:raise HTTPException(409,'Zdroj náhledu se změnil.')
    session.commit();fd=None;source_fd=None
    try:
        artifact = session.get(MusicArtifact, receipt.source.artifact_id)
        if artifact is None:
            raise HTTPException(409, 'Zdroj náhledu se změnil.')
        source=SimpleNamespace(id=receipt.source.artifact_id,size_bytes=receipt.source.size_bytes,
                               sha256=receipt.source.sha256,audio_format=artifact.audio_format)
        source_fd,source_signature=_open_artifact(source,with_signature=True)
        if _sig(os.fstat(source_fd))!=source_signature:raise HTTPException(409,'Zdroj se po ověření změnil.')
        fd,signature=_open_verified(identifier,receipt.result)
        os.lseek(fd,offset,os.SEEK_SET);remaining=min(length,receipt.result.size_bytes-offset);parts=[]
        while remaining:
            block=os.read(fd,remaining)
            if not block:raise HTTPException(409,'Náhled se během čtení změnil.')
            parts.append(block);remaining-=len(block)
        if _sig(os.fstat(fd))!=signature or _sig(os.fstat(source_fd))!=source_signature:raise HTTPException(409,'Náhled nebo jeho zdroj se během čtení změnil.')
        session.execute(text('BEGIN IMMEDIATE'));_expire(session);latest=_row(session,identifier)
        if latest is None:raise HTTPException(409,'Náhled již není dostupný.')
        current=_view(latest)
        if current.status!='ready' or current.result!=receipt.result or _source(current.proposal,session)!=current.source:raise HTTPException(409,'Náhled nebo jeho zdroj se změnil.')
        source_path=default_database_path().parent/'music-artifacts'/audio_name(receipt.source.artifact_id, source.audio_format)
        named=os.stat(source_path,follow_symlinks=False)
        if _sig(os.fstat(fd))!=signature or _sig(os.fstat(source_fd))!=source_signature or _sig(named)!=source_signature:raise HTTPException(409,'Náhled nebo jeho zdroj se během čtení změnil.')
        session.commit();data=b''.join(parts);end=offset+len(data)
        return Chunk(request_id=identifier,offset=offset,total_bytes=receipt.result.size_bytes,sha256=receipt.result.sha256,chunk_sha256=sha256(data).hexdigest(),base64=base64.b64encode(data).decode(),next_offset=end if end<receipt.result.size_bytes else None)
    except OSError:raise HTTPException(409,'Náhled nelze bezpečně přečíst.') from None
    finally:
        if fd is not None:os.close(fd)
        if source_fd is not None:os.close(source_fd)


def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_vst3_preview_policy LIMIT 2').fetchall()
    rows=db.execute('SELECT * FROM agent_vst3_preview_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(rows)>MAX_REQUESTS:raise ValueError('Too many preview requests')
    revision=0
    if settings:
        setting=dict(settings[0]);revision=setting['revision']
        if setting['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or setting['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
    pending=active=storage=0
    for row in rows:
        item=_view(row)
        if item.policy_revision>revision or _input(item.proposal)!=row['request_json'] or _json(item.source.model_dump())!=row['source_json']:raise ValueError('Invalid preview request')
        if item.result is not None and _json(item.result.model_dump())!=row['result_json']:raise ValueError('Invalid preview metadata')
        pending+=int(item.status in ('pending','approved'))
        if item.status in ('running','ready') or item.cleanup_status in ('pending','retained'):
            active+=1;storage+=item.reserved_bytes
    if pending>MAX_PENDING or active>MAX_ACTIVE or storage>MAX_STORAGE:raise ValueError('Too many active previews')

@router.get('/settings')
def read_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def write_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=data.mode:
        if old['revision']>=2147483647:raise HTTPException(409,'Byl dosažen limit verzí pravidla.')
        session.execute(text('''INSERT INTO agent_vst3_preview_policy(id,revision,mode) VALUES(1,:revision,:mode)
          ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
        session.execute(text("UPDATE agent_vst3_preview_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved')"),{'now':time.time()})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Receipt])
def list_requests(response:Response,status:Literal['pending','approved','running','ready','failed','uncertain','expired','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    rows=session.execute(text('SELECT * FROM agent_vst3_preview_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()
    result=[_view(row) for row in rows];session.commit();return result
@router.get('/cleanup-pending',response_model=CleanupPage)
def read_cleanup_pending(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return list_cleanup(session)
@router.get('/requests/{identifier}',response_model=Receipt)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return lookup(identifier,session)

@router.post('/requests/{identifier}/cleanup',response_model=Receipt)
def cleanup_local(identifier:str,session:Session=Depends(session_for_request)):
    return cleanup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Receipt)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='approved':result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='pending' or setting['mode']!='review' or setting['revision']!=row['policy_revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnily.')
    receipt=_view(row)
    if _source(receipt.proposal,session)!=receipt.source:raise HTTPException(409,'Zdrojová skladba se změnila.')
    session.execute(text("UPDATE agent_vst3_preview_requests SET status='approved' WHERE id=:id"),{'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Receipt)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již byla předána.')
    if row['status']!='rejected':session.execute(text("UPDATE agent_vst3_preview_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result
