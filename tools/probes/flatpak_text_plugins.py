#!/usr/bin/env python3
"""Probe text-plugin catalog/execution from an isolated, temporary Flatpak install."""
import argparse
import hashlib
import json
import os
import select
import signal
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
import hashlib,json,os,select,sqlite3,subprocess,sys
from pathlib import Path
from uuid import uuid4
from fastapi.testclient import TestClient
from newsrs.main import app
client=TestClient(app)
manual=os.environ.get('NEWSRS_PROBE_MANUAL_REGISTRY')=='1'
if manual:
    revision=None
    for path in json.loads(os.environ['NEWSRS_PROBE_PLUGIN_PATHS']):
        r=client.post('/api/v1/text-plugin-registry/inspect',json={'path':path})
        if r.status_code!=200:raise RuntimeError('Manual inspection failed')
        item=r.json()
        r=client.post('/api/v1/text-plugin-registry/add',json={'path':path,'plugin_id':item['plugin_id'],
            'version':item['version'],'manifest_sha256':item['manifest_sha256'],'expected_revision':revision,'confirmed':True})
        if r.status_code!=200:raise RuntimeError('Manual registration failed')
        revision=r.json()['revision']
updated=None
if os.environ.get('NEWSRS_PROBE_UPDATE')=='1':
    path=Path(json.loads(os.environ['NEWSRS_PROBE_PLUGIN_PATHS'])[0])
    manifest=json.loads(path.read_text()); provider=path.parent / manifest['entrypoint']
    source=provider.read_text(); old='Ukázkový návrh podle titulku: '; new='Aktualizovaný návrh podle titulku: '
    if source.count(old)!=1:raise RuntimeError('Unexpected test plugin source')
    provider.write_text(source.replace(old,new));manifest['entrypoint_sha256']=hashlib.sha256(provider.read_bytes()).hexdigest()
    manifest['version']='2.0.0';path.write_text(json.dumps(manifest))
    r=client.post('/api/v1/text-plugin-registry/inspect',json={'path':str(path)})
    if r.status_code!=200:raise RuntimeError('Updated plugin inspection failed')
    item=r.json(); payload={'path':str(path),'plugin_id':item['plugin_id'],'version':item['version'],
        'manifest_sha256':item['manifest_sha256'],'expected_revision':revision,'confirmed':True}
    if client.post('/api/v1/text-plugin-registry/update',json={**payload,'confirmed':False}).status_code!=422:
        raise RuntimeError('Unconfirmed update was not rejected')
    if client.post('/api/v1/text-plugin-registry/update',json={**payload,'expected_revision':None}).status_code!=409:
        raise RuntimeError('Stale update was not rejected')
    r=client.post('/api/v1/text-plugin-registry/update',json=payload)
    if r.status_code!=200:raise RuntimeError('Confirmed update failed')
    revision=r.json()['revision']
    updated=True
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
if updated:
    matches=[lyric for lyric in lyrics if lyric['generation']['plugin_id']=='newsrs-text-template']
    if len(matches)!=1 or matches[0]['generation']['plugin_version']!='2.0.0' or not matches[0]['current']['body'].startswith('Aktualizovaný návrh podle titulku: '):
        raise RuntimeError('Updated plugin output or provenance did not match')
manual_removed=None
if manual:
    item=plugins['plugins'][0]
    r=client.post('/api/v1/text-plugin-registry/remove',json={'plugin_id':item['plugin_id'],'expected_revision':revision,'confirmed':True})
    manual_removed=(r.status_code==200 and len(client.get('/api/v1/lyric-generations/plugins').json()['plugins'])==expected-1
                    and len(client.get('/api/v1/lyrics').json())==len(lyrics)
                    and Path(json.loads(os.environ['NEWSRS_PROBE_PLUGIN_PATHS'])[0]).is_file())
    if not manual_removed:raise RuntimeError('Manual removal failed')
isolation=None; isolation_detail=None
crash_child_exited=None; completed_snapshots_removed=None; crash_snapshot_remains=None; abandoned_snapshot_cleaned=None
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
        from newsrs import plugin_flatpak
        with plugin_flatpak.snapshot(b'print("synthetic")') as (fresh, _, _):
            abandoned_snapshot_cleaned=crash_snapshot_remains and list(data.glob('newsrs-text-plugin-*'))==[fresh.parent]
        if not abandoned_snapshot_cleaned or list(data.glob('newsrs-text-plugin-*')):raise RuntimeError('Abandoned snapshot was not cleaned safely')
    finally:
        if parent.poll() is None:parent.kill();parent.wait(timeout=5)
        parent.stdout.close();parent.stderr.close()
with sqlite3.connect(Path(os.environ['NEWSRS_DATA_DIR'])/'newsrs.sqlite3') as db:
    generation_count=db.execute('SELECT count(*) FROM lyric_generations').fetchone()[0]
print(json.dumps({'catalog_count':len(plugins['plugins']),'outcomes':outcomes,'drafts':len(lyrics),
                  'generation_count':generation_count,'isolation_plugin_passed':isolation,'isolation_detail':isolation_detail,
                  'manual_registration_and_removal':manual_removed,'confirmed_update_and_new_code_used':updated,
                  'crash_child_exited':crash_child_exited,'completed_snapshots_removed':completed_snapshots_removed,
                  'crash_snapshot_remains':crash_snapshot_remains,'abandoned_snapshot_cleaned':abandoned_snapshot_cleaned,'runtime':plugins['runtime'],
                  'bwrap_present':Path('/usr/bin/bwrap').is_file(),'prlimit_present':Path('/usr/bin/prlimit').is_file()}))
'''

UI_SERVER=r'''
import json,socket,sys,threading,time
from pathlib import Path
import uvicorn
from newsrs.local_ui import mount_web
from newsrs.main import app
listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(64)
origin='http://127.0.0.1:'+str(listener.getsockname()[1]);app.state.desktop_origin=origin
mount_web(app,Path('/app/share/newsrs/web'))
server=uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False,lifespan='off'))
thread=threading.Thread(target=lambda:server.run(sockets=[listener]),daemon=True);thread.start()
try:
 deadline=time.monotonic()+30
 while not server.started:
  if not thread.is_alive() or time.monotonic()>deadline:raise RuntimeError('UI did not start')
  time.sleep(.05)
 print(json.dumps({'origin':origin}),flush=True)
 if not sys.stdin.readline():raise RuntimeError('Browser did not finish')
finally:
 server.should_exit=True;thread.join(timeout=15);listener.close()
 if thread.is_alive():raise RuntimeError('UI did not stop')
'''

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-local',action='store_true');parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--expected-sha256',required=True)
    parser.add_argument('--with-portal',action='store_true',help='Use a private session bus for the Flatpak portal.')
    parser.add_argument('--verify-isolation',action='store_true',help='Run an extra synthetic filesystem/network isolation plugin.')
    parser.add_argument('--manual-registry',action='store_true',help='Register and revoke fixture plugins through the local API.')
    parser.add_argument('--verify-update',action='store_true',help='Update a temporary plugin and check its changed output.')
    parser.add_argument('--browser-update',action='store_true',help='Update a temporary plugin through packaged UI.')
    parser.add_argument('--chromium',type=Path)
    parser.add_argument('--expected-registry-sha256',help='Expected packaged registry implementation hash, required for manual registry.')
    args=parser.parse_args()
    if not args.run_synthetic_local:parser.error('Use --run-synthetic-local')
    if args.verify_isolation and not args.with_portal:parser.error('Isolation probe requires --with-portal')
    if args.manual_registry and (not args.with_portal or not args.expected_registry_sha256):parser.error('Manual registry requires a private portal and an expected registry hash')
    if args.browser_update and (not args.manual_registry or args.verify_update or args.chromium is None or not args.chromium.is_absolute() or not args.chromium.is_file()):
        parser.error('Browser update requires --manual-registry and absolute --chromium, without --verify-update')
    if args.verify_update and not args.manual_registry:parser.error('Update test requires --manual-registry')
    if args.manual_registry and args.verify_isolation:parser.error('Run the separate isolation and manual-registry probes independently')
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
        if args.manual_registry and hashlib.sha256((Path(location)/'files/lib/newsrs/python/newsrs/plugin_registry.py').read_bytes()).hexdigest()!=args.expected_registry_sha256:
            raise RuntimeError('Packaged registry differs from expected version')
        manifests=json.dumps([str(plugins/name/'manifest.json') for name in names])
        command=['flatpak','run','--user','--branch=prototype',
                 *(['--session-bus'] if args.with_portal else ['--sandbox','--unshare=network','--no-session-bus']),
                 '--nodevice=all','--nosocket=x11','--nosocket=wayland','--nosocket=pulseaudio',
                 f'--filesystem={root}:rw',f'--env=NEWSRS_DATA_DIR={data}',
                 *([f'--env=NEWSRS_PROBE_PLUGIN_PATHS={manifests}','--env=NEWSRS_PROBE_MANUAL_REGISTRY=1'] if args.manual_registry else [f'--env=NEWSRS_TEXT_PLUGIN_MANIFESTS={manifests}']),
                 '--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3','io.github.LucasHefi.NewsRS','-c',RUNNER]
        if args.verify_update:
            command[command.index('--command=python3'):command.index('--command=python3')] = ['--env=NEWSRS_PROBE_UPDATE=1']
        if args.verify_isolation:
            command[command.index('--command=python3'):command.index('--command=python3')] = ['--env=NEWSRS_PROBE_ISOLATION=1','--env=NEWSRS_PROBE_PRIVATE_VALUE=synthetic-private']
        if args.with_portal:
            command=['dbus-run-session','--',*command]
        if args.browser_update:
            command[-1]=UI_SERVER
            process=subprocess.Popen(command,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
            try:
                ready,_,_=select.select([process.stdout],[],[],40)
                if not ready:raise RuntimeError('Flatpak plugin UI did not start')
                line=process.stdout.readline()
                if not line:raise RuntimeError('Flatpak plugin UI exited: '+process.stderr.read()[-2000:])
                config=json.loads(line);config.update({'chromium':str(args.chromium.resolve()),'manifest':str(plugins/'text-template'/'manifest.json')})
                browser=subprocess.run(['node',str(ROOT/'tools/probes/flatpak_plugin_update_browser.cjs')],input=json.dumps(config),capture_output=True,text=True,timeout=120,env=os.environ.copy())
                if browser.returncode:raise RuntimeError('Flatpak plugin browser failed: '+browser.stderr[-2000:])
                result=json.loads(browser.stdout)
                process.communicate(input='done\n',timeout=25)
                if process.returncode or not result.get('ok'):raise RuntimeError('Flatpak plugin UI did not stop cleanly')
                result.update(bundle_sha256=args.expected_sha256,packaged_browser=True,synthetic_data=True,system_installation=False)
                print(json.dumps(result,indent=2));return
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:process.communicate(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL);process.communicate(timeout=10)
        proc=subprocess.run(command,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=90,check=True)
        result=json.loads(proc.stdout)
        if any(x['status'] not in ('completed','failed','rejected') for x in result['outcomes']):raise RuntimeError('Unexpected plugin result')
        if args.verify_isolation and not result['isolation_plugin_passed']:
            raise RuntimeError('Synthetic plugin isolation check failed: '+json.dumps(result))
        if args.verify_isolation and (len(result['outcomes']) != 3 or any(item['status'] != 'completed' for item in result['outcomes']) or result['drafts'] != 3):
            raise RuntimeError('Synthetic plugin generation failed: '+json.dumps(result))
        if args.manual_registry and (not result['manual_registration_and_removal'] or len(result['outcomes']) != 2 or any(item['status'] != 'completed' for item in result['outcomes']) or result['drafts'] != 2):
            raise RuntimeError('Manual plugin registry and generation failed: '+json.dumps(result))
        if args.verify_update and result['confirmed_update_and_new_code_used'] is not True:
            raise RuntimeError('Updated plugin was not verified')
        if args.verify_isolation and not (result['crash_child_exited'] and result['completed_snapshots_removed'] and result['crash_snapshot_remains'] and result['abandoned_snapshot_cleaned']):
            raise RuntimeError('Synthetic lifecycle check failed: '+json.dumps(result))
        result.update(bundle_sha256=args.expected_sha256,synthetic_data=True,disposable_installation=True,
                      parent_network_unshared=not args.with_portal,private_session_bus=args.with_portal,no_devices=True,system_installation=False)
        print(json.dumps(result,indent=2))

if __name__=='__main__':main()
