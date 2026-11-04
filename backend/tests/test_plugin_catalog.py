"""Multiple explicitly configured providers must remain unambiguous and pinned."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from uuid import uuid4

import pytest

from test_lyric_generation import setup_generation
from test_plugin_host import isolated_runtime

EXAMPLES = Path(__file__).resolve().parents[2] / 'examples/plugins'
pytestmark = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='The experimental plugin host is Linux-only')


def configure(root, monkeypatch):
    folders=[]
    for name in ('text-template','text-summary'):
        folder=root/name; shutil.copytree(EXAMPLES/name,folder); folders.append(folder)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST',raising=False)
    monkeypatch.setenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',json.dumps([str(f/'manifest.json') for f in folders]))
    return folders


def payload_for(payload, item, model):
    data={k:v for k,v in payload.items() if k!='endpoint'}
    return {**data,'request_key':str(uuid4()),'model':model,'plugin_id':item['plugin_id'],
            'plugin_version':item['version'],'manifest_sha256':item['manifest_sha256'],'confirm_plugin':True}


def test_catalog_validates_every_entry_and_hides_paths(setup_generation,tmp_path,monkeypatch):
    client, *_ = setup_generation
    monkeypatch.setattr('newsrs.lyric_generation.runtime_available',lambda:True)
    async def forbidden(*_args,**_kwargs): pytest.fail('Catalog must not execute plugins')
    monkeypatch.setattr('newsrs.plugin_host.asyncio.create_subprocess_exec',forbidden)
    folders=configure(tmp_path,monkeypatch)
    response=client.get('/api/v1/lyric-generations/plugins')
    assert response.headers['cache-control']=='no-store' and str(tmp_path) not in response.text
    result=response.json()
    assert result['reason'] is None and [x['plugin_id'] for x in result['plugins']]==['newsrs-text-template','newsrs-text-summary']
    assert all(x['permissions']==['selected_text'] and not x['runtime_verified'] for x in result['plugins'])
    monkeypatch.setenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',json.dumps([str(folders[0]/'manifest.json')]*2))
    assert client.get('/api/v1/lyric-generations/plugins').json()=={'plugins':[],'reason':'invalid_configuration','runtime':'unchecked'}
    for raw in ('{}','["relative.json"]','[123]', '[' + '"/tmp/a",'*9 + '"/tmp/z"]', 'x'*32769):
        monkeypatch.setenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',raw)
        assert client.get('/api/v1/lyric-generations/plugins').json()=={'plugins':[],'reason':'invalid_configuration','runtime':'unchecked'}
    monkeypatch.setenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',json.dumps([str(f/'manifest.json') for f in folders]))
    (folders[1]/'provider.py').write_text('tampered')
    assert client.get('/api/v1/lyric-generations/plugins').json()=={'plugins':[],'reason':'invalid_configuration','runtime':'unchecked'}


def test_legacy_single_and_list_can_coexist_but_not_duplicate(setup_generation,tmp_path,monkeypatch):
    client, *_=setup_generation
    folders=configure(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_TEXT_PLUGIN_MANIFEST',str(folders[0]/'manifest.json'))
    monkeypatch.setenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',json.dumps([str(folders[1]/'manifest.json')]))
    assert len(client.get('/api/v1/lyric-generations/plugins').json()['plugins'])==2
    assert client.get('/api/v1/lyric-generations/plugin-status').json()['plugin_id']=='newsrs-text-template'
    monkeypatch.setenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',json.dumps([str(folders[0]/'manifest.json')]))
    assert client.get('/api/v1/lyric-generations/plugins').json()['reason']=='invalid_configuration'


def test_selected_real_plugin_generates_own_provenance_and_revalidates(setup_generation,tmp_path,monkeypatch,isolated_runtime):
    client,payload,database,*_=setup_generation
    folders=configure(tmp_path,monkeypatch)
    first,second=client.get('/api/v1/lyric-generations/plugins').json()['plugins']
    a=payload_for(payload,first,'demo-template'); b=payload_for(payload,second,'demo-summary')
    assert client.post('/api/v1/lyric-generations/plugin',json={**b,'confirm_plugin':False}).status_code==422
    assert client.post('/api/v1/lyric-generations/plugin',json={**b,'manifest_sha256':'0'*64}).status_code==409
    for item in (a,b):
        response=client.post('/api/v1/lyric-generations/plugin',json=item)
        assert response.status_code==200 and response.json()['status']=='completed',response.text
    lyrics=client.get('/api/v1/lyrics').json()
    by_id={item['generation']['plugin_id']:item for item in lyrics}
    assert by_id[first['plugin_id']]['current']['body']=='Ukázkový návrh podle titulku: Testovaci zprava'
    assert by_id[second['plugin_id']]['current']['body']=='Ukázkový návrh podle souhrnu: Nedostupna fakta'
    assert by_id[second['plugin_id']]['generation']['plugin_entrypoint_sha256']==sha256((folders[1]/'provider.py').read_bytes()).hexdigest()
    from newsrs import backup_bundle
    archive=tmp_path/'plugin-catalog-backup.zip';backup_bundle.create_backup(tmp_path,archive)
    restored=tmp_path/'restored-catalog';backup_bundle.restore_backup(archive,restored)
    with sqlite3.connect(database) as original, sqlite3.connect(restored/'newsrs.sqlite3') as backup:
        query='SELECT plugin_id,plugin_version,manifest_sha256,entrypoint_sha256 FROM plugin_generations ORDER BY plugin_id'
        assert original.execute(query).fetchall()==backup.execute(query).fetchall()
    (folders[1]/'provider.py').write_text('tampered')
    # An already completed request is returned idempotently; a fresh call must not execute either stale entry.
    assert client.post('/api/v1/lyric-generations/plugin',json=b).json()['status']=='completed'
    assert client.post('/api/v1/lyric-generations/plugin',json={**a,'request_key':str(uuid4())}).status_code==409
    assert client.post('/api/v1/lyric-generations/plugin',json={**b,'request_key':str(uuid4())}).status_code==409


def test_missing_isolation_components_refuse_new_request_but_not_prior_result(setup_generation,tmp_path,monkeypatch,isolated_runtime):
    client,payload,database,*_=setup_generation
    configure(tmp_path,monkeypatch)
    item=client.get('/api/v1/lyric-generations/plugins').json()['plugins'][0]
    data=payload_for(payload,item,'demo-template')
    assert client.post('/api/v1/lyric-generations/plugin',json=data).json()['status']=='completed'
    monkeypatch.setattr('newsrs.lyric_generation.runtime_available',lambda:False)
    catalog=client.get('/api/v1/lyric-generations/plugins').json()
    assert catalog['runtime']=='unavailable' and len(catalog['plugins'])==2
    assert client.post('/api/v1/lyric-generations/plugin',json=data).json()['status']=='completed'
    response=client.post('/api/v1/lyric-generations/plugin',json={**data,'request_key':str(uuid4())})
    assert response.status_code==409 and 'izolované spuštění' in response.json()['detail']
    assert len(client.get('/api/v1/lyrics').json())==1
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM lyric_generations').fetchone() == (1,)
