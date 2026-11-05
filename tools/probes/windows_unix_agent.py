#!/usr/bin/env python3
"""Explore a scoped private agent socket on a disposable Windows runner."""
import json
import os
from pathlib import Path
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))

CLIENT=r'''
import http.client,json,socket,sys
config=json.loads(sys.stdin.readline())
class Local(http.client.HTTPConnection):
 def connect(self):
  self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.settimeout(5);self.sock.connect(config['path'])
def request(token=None,origin=False):
 c=Local('localhost',timeout=5);headers={'Host':'127.0.0.1'}
 if token:headers['Authorization']='Bearer '+token
 if origin:headers['Origin']='http://example.invalid'
 try:
  c.request('GET','/api/v1/playlist',headers=headers);r=c.getresponse();body=r.read(65536);return r.status,json.loads(body)
 finally:c.close()
empty,_=request();wrong,_=request(config['audio']);correct,data=request(config['playlist']);browser,_=request(config['playlist'],True)
print(json.dumps({'missing':empty,'wrong_scope':wrong,'valid':correct,'origin':browser,'entries':len(data.get('entries',[]))}))
'''


def main():
    if sys.platform!='win32' or os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('RUNNER_ENVIRONMENT')!='github-hosted' or len(sys.argv)!=1:
        raise SystemExit('Use only a disposable GitHub-hosted Windows runner.')
    if not hasattr(socket,'AF_UNIX'):
        print(json.dumps({'ok':False,'supported':False,'reason':'python_af_unix_unavailable',
                          'python_has_so_peercred':hasattr(socket,'SO_PEERCRED')}),flush=True)
        return
    runner=Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    from newsrs.windows_files import create_private_directory,hold_directory,require_private_directory_acl
    from newsrs.migrate import upgrade_database
    import uvicorn
    with tempfile.TemporaryDirectory(prefix='nrs-u-',dir=runner) as temporary:
        root=Path(temporary).resolve(strict=True);data=root/'data';data.mkdir()
        os.environ['NEWSRS_DATA_DIR']=str(data)
        for key in tuple(os.environ):
            if key.startswith('NEWSRS_AGENT_'):os.environ.pop(key)
        playlist=secrets.token_urlsafe(32);audio=secrets.token_urlsafe(32)
        os.environ['NEWSRS_AGENT_PLAYLIST_TOKEN']=playlist;os.environ['NEWSRS_AGENT_AUDIO_TOKEN']=audio
        upgrade_database(data/'newsrs.sqlite3')
        from newsrs.agent_audio_api import app
        app.state.unix_listener=True
        private=root/'p'
        with hold_directory(root):create_private_directory(private)
        require_private_directory_acl(private)
        path=private/'s'
        if len(os.fsencode(path))>100:raise RuntimeError('Test socket path is too long')
        server=None;thread=None
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
            listener.bind(str(path));listener.listen(8)
            info=path.lstat()
            server=uvicorn.Server(uvicorn.Config(app,proxy_headers=False,access_log=False,log_level='error',lifespan='off'))
            thread=threading.Thread(target=server.run,kwargs={'sockets':[listener]},daemon=True);thread.start()
            try:
                deadline=time.monotonic()+15
                while not server.started and thread.is_alive() and time.monotonic()<deadline:time.sleep(.05)
                if not server.started:raise RuntimeError('Private agent did not start')
                child=subprocess.run([sys.executable,'-I','-c',CLIENT],input=json.dumps({'path':str(path),'playlist':playlist,'audio':audio})+'\n',
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=20)
                if child.returncode:raise RuntimeError('Private socket client failed: '+child.stderr[-500:])
                value=json.loads(child.stdout)
                if value!={'missing':401,'wrong_scope':403,'valid':200,'origin':403,'entries':0}:
                    raise RuntimeError('Unexpected scoped-agent result: '+json.dumps(value))
                print(json.dumps({'ok':True,'separate_process':True,'scope_checks':value,
                    'socket_stat_is_socket':stat.S_ISSOCK(info.st_mode),'socket_is_symlink':path.is_symlink(),
                    'python_has_so_peercred':hasattr(socket,'SO_PEERCRED'),'private_directory_acl_checked':True}),flush=True)
            finally:
                server.should_exit=True;thread.join(timeout=10)
                if thread.is_alive():raise RuntimeError('Private agent did not stop')
        try:path.unlink()
        except FileNotFoundError:pass


if __name__=='__main__':main()
