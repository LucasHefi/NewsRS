#!/usr/bin/env python3
"""Probe text-plugin catalog/execution from an isolated, temporary Flatpak install."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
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
import json,os,select,sqlite3,subprocess,sys
from pathlib import Path
from uuid import uuid4
from fastapi.testclient import TestClient
from newsrs.main import app
client=TestClient(app)
plugins=client.get('/api/v1/lyric-generations/plugins').json()
articles=client.get('/api/v1/articles').json();prompts=client.get('/api/v1/prompts').json()
expected=3 if os.environ.get('NEWSRS_PROBE_ISOLATION')=='1' else 2
if len(plugins.get('plugins',[]))!=expected or len(articles)!=1 or len(prompts)!=1:raise RuntimeError('Fixture or catalog not available')
a=articles[0];p=prompts[0]; outcomes=[]
for item,model in zip(plugins['plugins'],['demo-template','demo-summary','demo-isolation']):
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
isolation=None; isolation_detail=None
crash_child_exited=None; completed_snapshots_removed=None; crash_snapshot_remains=None
if expected==3:
    found=[item for item in lyrics if item['generation']['plugin_id']=='newsrs-isolation-check']
    isolation=found[0]['current']['body']=='isolation-ok' if found else False
    isolation_detail=found[0]['current']['body'] if found else None
    data=Path(os.environ['NEWSRS_DATA_DIR'])
    completed_snapshots_removed=not list(data.glob('newsrs-text-plugin-*'))
    script="""import subprocess,sys
sys.path.insert(0,'/app/lib/newsrs/python')
from newsrs import plugin_flatpak
code=b"import os,time;os.write(1,b'R');time.sleep(4);os.write(1,b'L')"
with plugin_flatpak.snapshot(code) as (source,marker,digest), plugin_flatpak.sentinel() as sock:
 p=subprocess.Popen(plugin_flatpak.command(source,marker,digest,sock.getsockname()[1]),stdin=subprocess.DEVNULL,
                    stdout=sys.stdout,stderr=subprocess.DEVNULL,start_new_session=True)
 p.wait(timeout=20)
"""
    parent=subprocess.Popen([sys.executable,'-I','-S','-c',script],stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    try:
        ready,_,_=select.select([parent.stdout],[],[],25)
        if not ready or os.read(parent.stdout.fileno(),1)!=b'R':raise RuntimeError('Crash fixture did not start')
        parent.kill();parent.wait(timeout=5)
        closed,_,_=select.select([parent.stdout],[],[],7)
        crash_child_exited=bool(closed and os.read(parent.stdout.fileno(),1)==b'')
        crash_snapshot_remains=bool(list(data.glob('newsrs-text-plugin-*')))
        if not crash_child_exited:raise RuntimeError('Guarded child survived synthetic parent crash')
    finally:
        if parent.poll() is None:parent.kill();parent.wait(timeout=5)
        parent.stdout.close();parent.stderr.close()
with sqlite3.connect(Path(os.environ['NEWSRS_DATA_DIR'])/'newsrs.sqlite3') as db:
    generation_count=db.execute('SELECT count(*) FROM lyric_generations').fetchone()[0]
print(json.dumps({'catalog_count':len(plugins['plugins']),'outcomes':outcomes,'drafts':len(lyrics),
                  'generation_count':generation_count,'isolation_plugin_passed':isolation,'isolation_detail':isolation_detail,
                  'crash_child_exited':crash_child_exited,'completed_snapshots_removed':completed_snapshots_removed,
                  'crash_snapshot_remains':crash_snapshot_remains,'runtime':plugins['runtime'],
                  'bwrap_present':Path('/usr/bin/bwrap').is_file(),'prlimit_present':Path('/usr/bin/prlimit').is_file()}))
'''

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-local',action='store_true');parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--expected-sha256',required=True)
    parser.add_argument('--with-portal',action='store_true',help='Use a private session bus for the Flatpak portal.')
    parser.add_argument('--verify-isolation',action='store_true',help='Run an extra synthetic filesystem/network isolation plugin.')
    args=parser.parse_args()
    if not args.run_synthetic_local:parser.error('Use --run-synthetic-local')
    if args.verify_isolation and not args.with_portal:parser.error('Isolation probe requires --with-portal')
    bundle=args.bundle.resolve(strict=True)
    if hashlib.sha256(bundle.read_bytes()).hexdigest()!=args.expected_sha256:parser.error('Bundle hash mismatch')
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-plugin-') as tmp, socket.socket() as sentinel:
        root=Path(tmp);data=root/'data';data.mkdir(mode=0o700);plugins=root/'plugins';plugins.mkdir()
        for name in ('text-template','text-summary'):shutil.copytree(ROOT/'examples/plugins'/name,plugins/name)
        names=['text-template','text-summary']
        if args.verify_isolation:
            sentinel.bind(('127.0.0.1',0));sentinel.listen(4);port=sentinel.getsockname()[1]
            with socket.create_connection(('127.0.0.1',port),timeout=2):pass
            secret=data/'private-test-marker';secret.write_text('synthetic private marker')
            folder=plugins/'isolation-check';folder.mkdir()
            code='''import json, os, socket, sys\nfrom pathlib import Path\nreq=json.load(sys.stdin)\nchecks=[not Path(%r).exists(), not os.environ.get('NEWSRS_PROBE_PRIVATE_VALUE'), not any(Path(p).exists() for p in ('/dev/dri','/dev/snd','/dev/nvidia0','/run/dbus/system_bus_socket'))]\ns=socket.socket();s.settimeout(.5);checks.append(s.connect_ex(('127.0.0.1',%d))!=0);s.close()\ntry:\n fd=os.open(__file__,os.O_WRONLY)\n try:os.write(fd,b'x');checks.append(False)\n finally:os.close(fd)\nexcept OSError:checks.append(True)\nout={'protocol_version':'1.0','plugin_id':req['plugin_id'],'request_id':req['request_id'],'status':'ok','result':{'text':'isolation-ok' if all(checks) else 'isolation-failed:'+str(checks),'model':'demo-isolation'}}\nsys.stdout.write(json.dumps(out))\n''' % (str(secret),port)
            (folder/'provider.py').write_text(code)
            manifest={'manifest_version':1,'protocol_version':'1.0','plugin_id':'newsrs-isolation-check','version':'1.0.0',
                      'kind':'text-provider','entrypoint':'provider.py','entrypoint_sha256':hashlib.sha256(code.encode()).hexdigest(),
                      'capabilities':['text.generate'],'permissions':['selected_text']}
            (folder/'manifest.json').write_text(json.dumps(manifest));names.append('isolation-check')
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
        manifests=json.dumps([str(plugins/name/'manifest.json') for name in names])
        command=['flatpak','run','--user','--branch=prototype',
                 *(['--session-bus'] if args.with_portal else ['--sandbox','--unshare=network','--no-session-bus']),
                 '--nodevice=all','--nosocket=x11','--nosocket=wayland','--nosocket=pulseaudio',
                 f'--filesystem={root}:rw',f'--env=NEWSRS_DATA_DIR={data}',f'--env=NEWSRS_TEXT_PLUGIN_MANIFESTS={manifests}',
                 '--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3','io.github.LucasHefi.NewsRS','-c',RUNNER]
        if args.verify_isolation:
            command[command.index('--command=python3'):command.index('--command=python3')] = ['--env=NEWSRS_PROBE_ISOLATION=1','--env=NEWSRS_PROBE_PRIVATE_VALUE=synthetic-private']
        if args.with_portal:
            command=['dbus-run-session','--',*command]
        proc=subprocess.run(command,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=90,check=True)
        result=json.loads(proc.stdout)
        if any(x['status'] not in ('completed','failed','rejected') for x in result['outcomes']):raise RuntimeError('Unexpected plugin result')
        if args.verify_isolation and not result['isolation_plugin_passed']:
            raise RuntimeError('Synthetic plugin isolation check failed: '+json.dumps(result))
        if args.verify_isolation and (len(result['outcomes']) != 3 or any(item['status'] != 'completed' for item in result['outcomes']) or result['drafts'] != 3):
            raise RuntimeError('Synthetic plugin generation failed: '+json.dumps(result))
        if args.verify_isolation and not (result['crash_child_exited'] and result['completed_snapshots_removed'] and result['crash_snapshot_remains']):
            raise RuntimeError('Synthetic lifecycle check failed: '+json.dumps(result))
        result.update(bundle_sha256=args.expected_sha256,synthetic_data=True,disposable_installation=True,
                      parent_network_unshared=not args.with_portal,private_session_bus=args.with_portal,no_devices=True,system_installation=False)
        print(json.dumps(result,indent=2))

if __name__=='__main__':main()
