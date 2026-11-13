"""Scope-separated export of the actually served loopback M3U, without credentials."""
from hashlib import sha256
import os
import re
import httpx
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,model_validator
from newsrs.playlist import checked_local_m3u
from newsrs.music_styles import canonical_id

MAX_BYTES=160000
URL=re.compile(r'http://127\.0\.0\.1:([1-9][0-9]{0,4})/api/v1/playlist/entries/([0-9a-f-]{36})/audio\Z',re.ASCII)
INFO=re.compile(r'#EXTINF:([1-9][0-9]*),NewsRS ([1-9][0-9]*)\Z',re.ASCII)
class Export(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    revision:int=Field(ge=0,le=2147483647)
    entries:int=Field(ge=1,le=1000)
    port:int=Field(ge=1,le=65535)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    content:str=Field(max_length=MAX_BYTES)
    @model_validator(mode='after')
    def coherent(self):
        raw=self.content.encode('utf-8')
        if len(raw)>MAX_BYTES or sha256(raw).hexdigest()!=self.sha256 or not self.content.endswith('\n') or '\r' in self.content:raise ValueError('Invalid export')
        lines=self.content.splitlines()
        if len(lines)!=1+2*self.entries or lines[0]!='#EXTM3U':raise ValueError('Invalid playlist')
        ids=set()
        for i in range(self.entries):
            info=INFO.fullmatch(lines[1+i*2]);url=URL.fullmatch(lines[2+i*2])
            if info is None or url is None or int(info.group(2))!=i+1 or int(url.group(1))!=self.port:raise ValueError('Invalid playlist entry')
            canonical_id(url.group(2))
            if url.group(2) in ids:raise ValueError('Duplicate playlist entry')
            ids.add(url.group(2))
        return self

def ui_port():
    value=os.environ.get('NEWSRS_AGENT_LOCAL_UI_PORT','18765')
    if not value.isascii() or not value.isdecimal() or len(value)>5 or not 1<=int(value)<=65535:raise HTTPException(503,'Port místního rozhraní není správně nastaven.')
    return int(value)

def export(session):
    port=ui_port();expected,revision,count=checked_local_m3u(session,port);session.rollback()
    if len(expected)>MAX_BYTES:raise HTTPException(409,'Playlist je příliš velký.')
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{port}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(5,connect=2)) as client:
            with client.stream('GET','/api/v1/playlist/local.m3u',headers={'Accept-Encoding':'identity'}) as response:
                if response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity' or response.headers.get('content-type','').split(';',1)[0].lower()!='audio/x-mpegurl':raise HTTPException(409,'Místní rozhraní playlist neposkytuje; ověřte jeho spuštění a přístup.')
                data=bytearray()
                for block in response.iter_raw():
                    data.extend(block)
                    if len(data)>MAX_BYTES:raise HTTPException(409,'Místní playlist je příliš velký.')
    except httpx.HTTPError:
        raise HTTPException(409,'Místní rozhraní playlist neposkytuje; ověřte jeho spuštění a přístup.') from None
    if bytes(data)!=expected:raise HTTPException(409,'Místní rozhraní vrací jiný playlist nebo se mezitím změnil.')
    current,current_revision,_=checked_local_m3u(session,port);session.rollback()
    if current_revision!=revision or current!=expected:raise HTTPException(409,'Playlist se mezitím změnil; vyžádejte export znovu.')
    return Export(revision=revision,entries=count,port=port,sha256=sha256(expected).hexdigest(),content=expected.decode('utf-8'))
