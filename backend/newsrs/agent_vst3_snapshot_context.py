"""guarded context for one managed Flatpak VST3 snapshot."""
import time

import httpx
from fastapi import APIRouter,HTTPException,Request,Response
from pydantic import BaseModel,ConfigDict,Field,TypeAdapter

from newsrs import vst3_flatpak,vst3_snapshot_cleanup as cleanup
from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port
from newsrs.obs_video_apply import _local

router=APIRouter(prefix='/api/v1/agent-vst3-snapshot-context',tags=['agent-vst3-snapshot-context'])


class SnapshotInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name:str=Field(pattern=r'^newsrs-vst3-snapshot-[a-z0-9_]{8}$')
    token:str=Field(pattern=r'^[a-f0-9]{32}$')


class BridgeInput(SnapshotInput):
    dataset_tag:str=Field(pattern=r'^[0-9a-f]{64}$')


class Context(SnapshotInput):
    identity:str=Field(pattern=r'^[0-9a-f]{64}$')
    size_bytes:int=Field(ge=0,le=cleanup.MAX_BYTES)
    observed_at:float=Field(ge=0,allow_inf_nan=False)


def snapshot(data:SnapshotInput) -> Context:
    try:value=cleanup.inspect_snapshot(data.name,data.token)
    except (OSError,ValueError,UnicodeError,cleanup.SnapshotUnsafe,vst3_flatpak.SnapshotBusy):
        raise HTTPException(409,'Dočasnou kopii nelze bezpečně ověřit.') from None
    return Context(**value,observed_at=time.time())


@router.post('/context',response_model=Context)
def local(data:SnapshotInput,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store';return snapshot(data)


@router.post('/bridge',response_model=Context)
def bridge(data:BridgeInput,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Datová sada se změnila.')
    result=snapshot(SnapshotInput(name=data.name,token=data.token))
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Datová sada se změnila.')
    return result


def call(data:SnapshotInput) -> Context:
    tag=_dataset_tag()
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(10,connect=2)) as client:
            with client.stream('POST','/api/v1/agent-vst3-snapshot-context/bridge',json={**data.model_dump(),'dataset_tag':tag},headers={'Accept-Encoding':'identity'}) as response:
                if (response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity'
                        or response.headers.get('content-type','').split(';',1)[0].lower()!='application/json'):raise ValueError
                raw=bytearray()
                for block in response.iter_raw():
                    raw.extend(block)
                    if len(raw)>4096:raise ValueError
        result=TypeAdapter(Context).validate_json(bytes(raw))
        if _dataset_tag()!=tag or (result.name,result.token)!=(data.name,data.token) or not 0<=time.time()-result.observed_at<=15:raise ValueError
        return result
    except (httpx.HTTPError,httpx.StreamError,ValueError,TypeError,UnicodeError,OSError):
        raise HTTPException(503,'Dočasnou kopii nelze ověřit.') from None
