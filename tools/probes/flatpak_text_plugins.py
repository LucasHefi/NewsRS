#!/usr/bin/env python3
"""Probe text-plugin catalog/execution from an isolated, temporary Flatpak install."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))
from fastapi.testclient import TestClient
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse

RUNNER=r'''
import json,os,sqlite3,sys
from pathlib import Path
from uuid import uuid4
from fastapi.testclient import TestClient
from newsrs.main import app
client=TestClient(app)
plugins=client.get('/api/v1/lyric-generations/plugins').json()
articles=client.get('/api/v1/articles').json();prompts=client.get('/api/v1/prompts').json()
if len(plugins.get('plugins',[]))!=2 or len(articles)!=1 or len(prompts)!=1:raise RuntimeError('Fixture or catalog not available')
a=articles[0];p=prompts[0]; outcomes=[]
for item,model in zip(plugins['plugins'],['demo-template','demo-summary']):
    payload={'request_key':str(uuid4()),'article_id':a['id'],'article_revision_id':a['current_revision_id'],
             'prompt_id':p['id'],'prompt_revision_id':p['current']['id'],'title':'synthetic','model':model,'style':'',
             'output_limit':100,'timeout_seconds':10,'plugin_id':item['plugin_id'],'plugin_version':item['version'],
             'manifest_sha256':item['manifest_sha256'],'confirm_plugin':True}
    response=client.post('/api/v1/lyric-generations/plugin',json=payload)
    value=response.json()
    if response.status_code == 200:
        outcomes.append({'plugin_id':item['plugin_id'],'http_status':200,'status':value['status'],'failure_code':value['failure_code']})
    elif response.status_code == 409 and plugins['runtime'] == 'unavailable':
        outcomes.append({'plugin_id':item['plugin_id'],'http_status':409,'status':'rejected','failure_code':'runtime_unavailable'})
    else:raise RuntimeError('Unexpected HTTP status '+str(response.status_code))
lyrics=client.get('/api/v1/lyrics').json()
with sqlite3.connect(Path(os.environ['NEWSRS_DATA_DIR'])/'newsrs.sqlite3') as db:
    generation_count=db.execute('SELECT count(*) FROM lyric_generations').fetchone()[0]
print(json.dumps({'catalog_count':len(plugins['plugins']),'outcomes':outcomes,'drafts':len(lyrics),
                  'generation_count':generation_count,'runtime':plugins['runtime'],'bwrap_present':Path('/usr/bin/bwrap').is_file(),'prlimit_present':Path('/usr/bin/prlimit').is_file()}))
'''

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-local',action='store_true');parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--expected-sha256',required=True)
    args=parser.parse_args()
    if not args.run_synthetic_local:parser.error('Use --run-synthetic-local')
    bundle=args.bundle.resolve(strict=True)
    if hashlib.sha256(bundle.read_bytes()).hexdigest()!=args.expected_sha256:parser.error('Bundle hash mismatch')
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-plugin-') as tmp:
        root=Path(tmp);data=root/'data';data.mkdir(mode=0o700);plugins=root/'plugins';plugins.mkdir()
        for name in ('text-template','text-summary'):shutil.copytree(ROOT/'examples/plugins'/name,plugins/name)
        dirs={name:root/name for name in ('home','xdg-data','config','cache','runtime','installation')}
        for path in dirs.values():path.mkdir(mode=0o700)
        env={'HOME':str(dirs['home']),'XDG_DATA_HOME':str(dirs['xdg-data']),'XDG_CONFIG_HOME':str(dirs['config']),
             'XDG_CACHE_HOME':str(dirs['cache']),'XDG_RUNTIME_DIR':str(dirs['runtime']),'FLATPAK_USER_DIR':str(dirs['installation']),
             'DBUS_SESSION_BUS_ADDRESS':'unix:path=/nonexistent','PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        os.environ['NEWSRS_DATA_DIR']=str(data);database=data/'newsrs.sqlite3';upgrade_database(database)
        with TestClient(app) as client:
            def expect(r,code=200):
                if r.status_code!=code:raise RuntimeError('Fixture status '+str(r.status_code))
                return r.json()
            feed=expect(client.post('/api/v1/feeds',json={'title':'Fiktivní','url':'https://example.org/rss'}),201)
            xml=b'<rss><channel><item><guid>1</guid><title>Test</title><description>Fiktivni souhrn</description></item></channel></rss>'
            with patch('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,xml,None,None,url)):
                expect(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
            article=expect(client.get('/api/v1/articles'))[0]
            expect(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'selected'}))
            expect(client.post('/api/v1/prompts',json={'name':'Prompt','instruction':'Fiktivní pokyn'}),201)
        subprocess.run(['flatpak','install','--user','--bundle','--noninteractive','--no-related','--no-deps','--assumeyes',str(bundle)],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=90)
        location=subprocess.run(['flatpak','info','--user','--show-location','io.github.LucasHefi.NewsRS','prototype'],env=env,capture_output=True,text=True,check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(dirs['installation'].resolve()):raise RuntimeError('Unexpected installation')
        manifests=json.dumps([str(plugins/name/'manifest.json') for name in ('text-template','text-summary')])
        command=['flatpak','run','--user','--branch=prototype','--sandbox','--unshare=network','--nodevice=all','--no-session-bus',
                 f'--filesystem={root}:rw',f'--env=NEWSRS_DATA_DIR={data}',f'--env=NEWSRS_TEXT_PLUGIN_MANIFESTS={manifests}',
                 '--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3','io.github.LucasHefi.NewsRS','-c',RUNNER]
        proc=subprocess.run(command,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=90,check=True)
        result=json.loads(proc.stdout)
        if any(x['status'] not in ('completed','failed','rejected') for x in result['outcomes']):raise RuntimeError('Unexpected plugin result')
        result.update(bundle_sha256=args.expected_sha256,synthetic_data=True,disposable_installation=True,no_network=True,no_devices=True,system_installation=False)
        print(json.dumps(result,indent=2))

if __name__=='__main__':main()
