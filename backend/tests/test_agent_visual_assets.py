import asyncio,base64,os,socket,subprocess,sys,time
from hashlib import sha256
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue
from test_visual_media import PNG,upload

READ='r'*43
BYTES='b'*43

def setup(tmp_path,monkeypatch):
    _,engine,_,_,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_ASSETS_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_VISUAL_ASSETS_BYTES_TOKEN',BYTES)
    item=upload(ui).json();return engine,ui,client(),item

def test_metadata_and_chunks_have_independent_scopes(tmp_path,monkeypatch):
    engine,ui,agent,asset=setup(tmp_path,monkeypatch);base='/api/v1/visual-assets';identifier=asset['id']
    try:
        assert agent.get(base,headers=auth(BYTES)).status_code==403
        assert agent.get(base+'/capabilities',headers=auth(BYTES)).status_code==403
        capabilities=agent.get(base+'/capabilities',headers=auth(READ))
        assert capabilities.status_code==200 and capabilities.headers['cache-control']=='private, no-store'
        assert capabilities.json()==ui.get('/api/v1/visual/capabilities').json()
        assert agent.get(base+'/'+identifier+'/chunk',headers=auth(READ)).status_code==403
        detail=agent.get(base+'/'+identifier,headers=auth(READ));assert detail.status_code==200 and detail.headers['cache-control']=='private, no-store'
        value=detail.json();assert value['sha256']==sha256(PNG).hexdigest() and value['size_bytes']==len(PNG)
        one=agent.get(base+'/'+identifier+'/chunk?length=8',headers=auth(BYTES));assert one.status_code==200
        first=one.json();assert base64.b64decode(first['base64'])==PNG[:8] and first['next_offset']==8
        assert agent.get(base+'/'+identifier+'/chunk?offset=8',headers=auth(BYTES)).status_code==422
        assert agent.get(base+'/'+identifier+'/chunk?offset=8&expected_sha256='+'0'*64,headers=auth(BYTES)).status_code==409
        second=agent.get(base+'/'+identifier+'/chunk?offset=8&expected_sha256='+value['sha256'],headers=auth(BYTES)).json()
        assert base64.b64decode(second['base64'])==PNG[8:] and second['next_offset'] is None
        assert agent.get(base+'/'+identifier+'/chunk?offset='+str(len(PNG)),headers=auth(BYTES)).status_code==422
        assert agent.get(base+'/'+str(uuid4()),headers=auth(READ)).status_code==404
        path=tmp_path/'visual-assets'/(identifier+'.bin');raw=path.read_bytes();path.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
        assert agent.get(base+'/'+identifier,headers=auth(READ)).status_code==200
        assert agent.get(base+'/'+identifier+'/chunk',headers=auth(BYTES)).status_code==409
    finally:engine.dispose()

def test_pagination_stable_when_new_asset_inserted(tmp_path,monkeypatch):
    engine,ui,agent,first=setup(tmp_path,monkeypatch)
    try:
        second=upload(ui,title='Druha').json();third=upload(ui,title='Treti').json();base='/api/v1/visual-assets'
        page=agent.get(base+'?limit=2',headers=auth(READ)).json();ids=[x['id'] for x in page['items']];assert len(ids)==2 and page['next_cursor']
        cursor=page['next_cursor'];new=upload(ui,title='Pozdejsi').json()
        tail=agent.get(base,params={'limit':2,'before_time':cursor['created_at'],'before_id':cursor['id']},headers=auth(READ)).json()
        all_ids=ids+[x['id'] for x in tail['items']]
        assert set(all_ids)=={first['id'],second['id'],third['id']} and new['id'] not in all_ids and tail['next_cursor'] is None
        assert agent.get(base,params={'before_id':first['id']},headers=auth(READ)).status_code==422
    finally:engine.dispose()

def test_real_stdio_mcp_visual_chunks(tmp_path,monkeypatch):
    engine,ui,agent,asset=setup(tmp_path,monkeypatch)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/visual-assets',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VISUAL_ASSETS_READ_TOKEN':READ,'NEWSRS_AGENT_VISUAL_ASSETS_BYTES_TOKEN':BYTES,'NEWSRS_MCP_ALLOWED_SCOPES':'VISUAL_ASSETS_READ,VISUAL_ASSETS_BYTES'})
        async def scenario():
            async with Client(params) as mcp:
                capabilities=await mcp.call_tool('get_visual_media_capabilities',{})
                assert not capabilities.is_error and capabilities.structured_content==ui.get('/api/v1/visual/capabilities').json()
                items=await mcp.call_tool('list_visual_assets',{});assert not items.is_error and items.structured_content['items'][0]['id']==asset['id']
                detail=await mcp.call_tool('get_visual_asset',{'asset_id':asset['id']});assert not detail.is_error
                digest=detail.structured_content['sha256'];output=bytearray();offset=0
                while offset is not None:
                    data={'asset_id':asset['id'],'offset':offset,'length':8}
                    if offset:data['expected_sha256']=digest
                    part=await mcp.call_tool('read_visual_asset_chunk',data);assert not part.is_error,part
                    result=part.structured_content;output.extend(base64.b64decode(result['base64']));offset=result['next_offset']
                assert bytes(output)==PNG and sha256(output).hexdigest()==digest
        asyncio.run(scenario())
    finally:service.terminate();service.wait(timeout=10);engine.dispose()

def test_capability_schema_rejects_coerced_or_extra_data():
    from newsrs.agent_visual_assets import Capabilities
    for bad in ({'media_files_available':1}, {'media_files_available':True,'path':'secret'}, {}):
        with pytest.raises(ValueError):Capabilities.model_validate(bad)

def test_capability_is_read_fresh_from_service(monkeypatch):
    from newsrs import visual_media
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_ASSETS_READ_TOKEN',READ)
    state={'available':False}
    monkeypatch.setattr(visual_media,'visual_capabilities',lambda _enabled:{'media_files_available':state['available']})
    agent=client()
    assert agent.get('/api/v1/visual-assets/capabilities').status_code==401
    assert agent.get('/api/v1/visual-assets/capabilities',headers=auth(READ)).json()=={'media_files_available':False}
    state['available']=True
    assert agent.get('/api/v1/visual-assets/capabilities',headers=auth(READ)).json()=={'media_files_available':True}

def test_change_after_verification_is_rejected(tmp_path,monkeypatch):
    from newsrs import visual_media
    engine,ui,agent,asset=setup(tmp_path,monkeypatch);original=visual_media._open_asset
    def change_after_hash(row,*,with_signature=False):
        result=original(row,with_signature=with_signature)
        path=tmp_path/'visual-assets'/(asset['id']+'.bin');raw=path.read_bytes();path.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
        return result
    monkeypatch.setattr(visual_media,'_open_asset',change_after_hash)
    try:
        assert agent.get('/api/v1/visual-assets/'+asset['id']+'/chunk',headers=auth(BYTES)).status_code==409
    finally:engine.dispose()

def test_chunk_schema_rejects_invalid_hash_range_and_base64():
    from newsrs.agent_visual_assets import Chunk
    payload={'asset_id':str(uuid4()),'media_type':'image/png','offset':0,'total_bytes':len(PNG),'sha256':sha256(PNG).hexdigest(),
             'chunk_sha256':sha256(PNG).hexdigest(),'base64':base64.b64encode(PNG).decode('ascii'),'next_offset':None}
    Chunk.model_validate(payload)
    for bad in ({'chunk_sha256':'0'*64},{'total_bytes':len(PNG)-1},{'base64':'**invalid**'},{'next_offset':1}):
        with pytest.raises(ValueError):Chunk.model_validate({**payload,**bad})
