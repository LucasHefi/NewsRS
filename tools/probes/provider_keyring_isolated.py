#!/usr/bin/env python3
"""Exercise a synthetic key in a private D-Bus/keyring session and network namespace.

The real home, session bus, devices and host network are not available. Only the
explicit --run-disposable-keyring mode executes the test. No output contains a key.
"""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[2]
TOKEN='K'*43
SECRET='synthetic-disposable-key-42'

def inner():
    root=Path('/tmp/work').resolve(strict=True)
    if os.getuid()!=0 or Path('/home/jolanda').exists():raise RuntimeError('User home is not isolated')
    mounts={}
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        left,right=line.split(' - ',1);fields=left.split();mounts[fields[4]]=(fields[5].split(','),right.split()[0])
    if not all(mounts.get(path,(None,None))[1]=='tmpfs' for path in ('/home','/root','/run','/tmp')):raise RuntimeError('Private mounts are missing')
    if 'ro' not in mounts.get('/tmp/project',([],None))[0]:raise RuntimeError('Project is not read-only')
    if os.environ.get('XDG_DATA_HOME')!='/tmp/work/xdg-data' or os.environ.get('XDG_RUNTIME_DIR')!='/tmp/work/runtime':raise RuntimeError('Storage is not isolated')
    if Path('/run/user/1000/bus').exists() or Path('/run/dbus/system_bus_socket').exists():raise RuntimeError('Host bus is visible')
    if not Path(os.environ['NEWSRS_DATA_DIR']).resolve().is_relative_to(root):raise RuntimeError('Dataset is not isolated')
    if not os.environ.get('DBUS_SESSION_BUS_ADDRESS','').startswith('unix:'):raise RuntimeError('Private bus is unavailable')
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(('127.0.0.1',int(os.environ['NEWSRS_ISOLATION_HOST_PORT'])))==0:raise RuntimeError('Host network is reachable')
    keyring=subprocess.Popen(['/usr/bin/gnome-keyring-daemon','--foreground','--unlock','--components=secrets'],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,text=True)
    processes=[]
    try:
        keyring.stdin.write('synthetic-disposable-password\n');keyring.stdin.close()
        for _ in range(100):
            if keyring.poll() is not None:raise RuntimeError('Disposable keyring exited')
            check=subprocess.run(['/usr/bin/gdbus','call','--session','--dest','org.freedesktop.DBus','--object-path','/org/freedesktop/DBus',
                                  '--method','org.freedesktop.DBus.NameHasOwner','org.freedesktop.secrets'],capture_output=True,text=True,timeout=2)
            if check.returncode==0 and 'true' in check.stdout.lower():break
            time.sleep(.1)
        else:raise RuntimeError('Disposable keyring did not start')
        from newsrs.credential_store import CredentialStore
        from newsrs.migrate import upgrade_database
        store=CredentialStore.system();store.put('openai',SECRET)
        assert store.get('openai')==SECRET and store.get('anthropic') is None
        database=root/'newsrs-data';database.mkdir(mode=0o700);upgrade_database(database/'newsrs.sqlite3')
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
        env=os.environ.copy();env.update(NEWSRS_AGENT_LOCAL_UI_PORT=str(ui_port),NEWSRS_AGENT_PROVIDER_STATUS_TOKEN=TOKEN,NEWSRS_AGENT_JOBS_TOKEN='J'*43)
        processes=[subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.main:app','--host','127.0.0.1','--port',str(ui_port),'--no-proxy-headers'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL),
                   subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers'],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)]
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/jobs',{'Authorization':'Bearer '+'J'*43})]:
            for _ in range(150):
                if any(p.poll() is not None for p in processes):raise RuntimeError('Disposable service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=1):pass
                    break
                except URLError:time.sleep(.1)
            else:raise RuntimeError('Disposable service unavailable')
        from mcp import Client
        from mcp.client.stdio import StdioServerParameters
        mcp_env={**env,'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_MCP_ALLOWED_SCOPES':'PROVIDER_STATUS'}
        options=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=str(ROOT/'backend'),env=mcp_env)
        async def test():
            async with Client(options) as mcp:
                for provider,present in [('openai',True),('anthropic',False)]:
                    result=await mcp.call_tool('check_provider_credential',{'provider':provider})
                    assert not result.is_error and result.structured_content['present'] is present
                    assert SECRET not in str(result.structured_content) and SECRET not in str(result.content)
                assert store.delete('openai')
                result=await mcp.call_tool('check_provider_credential',{'provider':'openai'})
                assert not result.is_error and result.structured_content['present'] is False
        asyncio.run(test())
        print(json.dumps({'ok':True,'private_dbus':True,'disposable_keyring':True,'real_secret_service':True,'real_mcp_client':True,'isolated_network':True,'synthetic_key_removed':True}))
    finally:
        for process in processes:process.terminate()
        for process in processes:
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait()
        keyring.terminate()
        try:keyring.wait(timeout=5)
        except subprocess.TimeoutExpired:keyring.kill();keyring.wait()

def main():
    if sys.argv[1:] == ['--child']:
        inner();return
    if sys.argv[1:] != ['--run-disposable-keyring']:raise SystemExit('Expected --run-disposable-keyring')
    if os.getuid()!=1000:raise SystemExit('Expected ordinary local user')
    with tempfile.TemporaryDirectory(prefix='newsrs-keyring-isolated-') as directory:
        root=Path(directory)
        for name in ('xdg-data','xdg-config','runtime'):(root/name).mkdir(mode=0o700)
        config=Path('/usr/share/dbus-1/session.conf').read_text()
        (root/'session.conf').write_text(config.replace('</busconfig>','<apparmor mode="disabled"/>\n</busconfig>'))
        python='/tmp/project/.venv/bin/python'
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(1)
        host_port=listener.getsockname()[1]
        with socket.create_connection(('127.0.0.1',host_port),timeout=2):
            accepted,_=listener.accept();accepted.close()
        cmd=['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0','--ro-bind','/','/',
             '--tmpfs','/home','--tmpfs','/root','--tmpfs','/run','--tmpfs','/tmp','--proc','/proc','--dev','/dev',
             '--dir','/tmp/work','--bind',directory,'/tmp/work','--dir','/tmp/project','--ro-bind',str(ROOT),'/tmp/project','--clearenv','--setenv','PATH','/usr/bin:/usr/sbin',
             '--setenv','LANG','C.UTF-8','--setenv','XDG_DATA_HOME','/tmp/work/xdg-data','--setenv','XDG_CONFIG_HOME','/tmp/work/xdg-config',
             '--setenv','XDG_RUNTIME_DIR','/tmp/work/runtime','--setenv','NEWSRS_DATA_DIR','/tmp/work/newsrs-data',
             '--setenv','PYTHONPATH','/tmp/project/backend','--setenv','NEWSRS_ISOLATION_HOST_PORT',str(host_port),'--','/usr/bin/dbus-run-session','--config-file=/tmp/work/session.conf','--',python,'/tmp/project/tools/probes/provider_keyring_isolated.py','--child']
        try:result=subprocess.run(cmd,capture_output=True,text=True,timeout=100)
        finally:listener.close()
        if result.returncode:
            print('Isolated keyring test failed; no user keyring was used.',file=sys.stderr)
            print(result.stderr[-3000:],file=sys.stderr);raise SystemExit(result.returncode)
        data=json.loads(result.stdout.strip().splitlines()[-1]);assert data.get('ok') is True
        print(json.dumps(data))

if __name__=='__main__':main()
