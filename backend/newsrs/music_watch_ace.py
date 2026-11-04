"""Narrow local ACE-Step verifier owned by an explicitly started music watcher.

Only fixed preflight/verification operations are accepted. No command, code,
lyrics, environment or output path is accepted from the client. Same-user IPC
is not a security boundary against other processes running as that user.
"""
import hmac
import json
import os
from pathlib import Path
import socket
import stat
import struct
import threading

from newsrs import acestep_catalog, acestep_settings, acestep_worker
from newsrs.music_watch_status import TOKEN, _private_regular, _unlocked, observe

MAX_REQUEST = 16384
MAX_REPLY = 1024
OPERATIONS = {'preflight', 'verify_candidate', 'verify_current'}


def socket_path(root: Path, token: str) -> Path:
    if not TOKEN.fullmatch(token): raise ValueError('Invalid watcher identity')
    return root / ('.ace-' + token + '.sock')


def _message(connection, limit):
    chunks=bytearray()
    while len(chunks) <= limit:
        data=connection.recv(min(1024,limit+1-len(chunks)))
        if not data:break
        chunks.extend(data)
        if b'\n' in data:break
    if len(chunks)>limit or not chunks.endswith(b'\n') or chunks.count(b'\n')!=1:
        raise ValueError('Invalid message')
    return json.loads(chunks)


class Server:
    def __init__(self, root: Path, token: str):
        self.root=root;self.token=token;self.path=socket_path(root,token)
        self.listener=None;self.thread=None;self.thread_started=False;self.directory=None;self.stopped=threading.Event()
        self.capacity=threading.BoundedSemaphore(3);self.verifier=threading.Lock();self.identity=None

    def start(self):
        if not hasattr(socket,'SO_PEERCRED'):raise OSError('Peer identity unavailable')
        listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        try:
            self.directory=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            root_info=os.fstat(self.directory)
            if root_info.st_uid!=os.getuid() or root_info.st_mode & 0o077:raise OSError('Unsafe data directory')
            # A random per-watcher name is never removed before binding.
            listener.bind(self.address())
            info=os.stat(self.path.name,dir_fd=self.directory,follow_symlinks=False);self.identity=(info.st_dev,info.st_ino)
            os.chmod(self.path.name,0o600,dir_fd=self.directory,follow_symlinks=False)
            info=os.stat(self.path.name,dir_fd=self.directory,follow_symlinks=False)
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
                raise OSError('Unsafe socket')
            if self.identity != (info.st_dev,info.st_ino):raise OSError('Socket changed')
            listener.listen(4);listener.settimeout(.5);self.listener=listener
            self.thread=threading.Thread(target=self._serve,daemon=True,name='newsrs-ace-verifier')
            self.thread.start();self.thread_started=True
        except Exception:
            listener.close();self.close();raise

    def address(self):
        return f'/proc/self/fd/{self.directory}/{self.path.name}'

    def _serve(self):
        while not self.stopped.is_set():
            try: connection,_=self.listener.accept()
            except socket.timeout:continue
            except OSError:break
            if not self.capacity.acquire(blocking=False):connection.close();continue
            try:threading.Thread(target=self._handle,args=(connection,),daemon=True).start()
            except RuntimeError:connection.close();self.capacity.release()

    def _handle(self, connection):
        try:
            connection.settimeout(5)
            raw=connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize('3i'))
            _pid,uid,_gid=struct.unpack('3i',raw)
            if uid!=os.getuid():return
            value=_message(connection,MAX_REQUEST)
            if (type(value) is not dict or set(value)!={'operation','root','instance'} or value['operation'] not in OPERATIONS
                    or not isinstance(value['instance'],str) or not hmac.compare_digest(value['instance'],self.token)):
                return
            candidate=acestep_settings.clean_path(value['root']);operation=value['operation']
            if operation=='preflight':
                ok=(acestep_catalog.configured_root()==candidate and acestep_catalog.runtime_at_root(candidate) is not None)
            else:
                # The watcher may be launched with an explicit override. Never
                # accept a UI choice that its worker would silently ignore.
                override=os.environ.get('NEWSRS_ACESTEP_ROOT','')
                if ((override and override!=candidate) or
                    (operation=='verify_current' and acestep_catalog.configured_root()!=candidate)):
                    ok=False
                elif not self.verifier.acquire(blocking=False):
                    ok=False
                else:
                    try:
                        with acestep_worker.verified_files(acestep_worker.AceRuntime(Path(candidate))):pass
                        current_override=os.environ.get('NEWSRS_ACESTEP_ROOT','')
                        ok=((not current_override or current_override==candidate) and
                            (operation!='verify_current' or acestep_catalog.configured_root()==candidate))
                    except Exception:
                        ok=False
                    finally:self.verifier.release()
            data=json.dumps({'instance':self.token,'ok':bool(ok)},separators=(',',':')).encode()+b'\n'
            connection.sendall(data)
        except (OSError,ValueError,TypeError,UnicodeError,RecursionError,struct.error,acestep_settings.SettingsError):
            pass
        finally:
            connection.close();self.capacity.release()

    def close(self):
        self.stopped.set()
        if self.listener:
            self.listener.close()
        if self.thread_started:self.thread.join(timeout=2)
        if self.directory is not None:
            try:
                info=os.stat(self.path.name,dir_fd=self.directory,follow_symlinks=False)
                if self.identity==(info.st_dev,info.st_ino) and stat.S_ISSOCK(info.st_mode):os.unlink(self.path.name,dir_fd=self.directory)
            except OSError:pass
            os.close(self.directory);self.directory=None


def _identity(root: Path):
    if observe(root)['state']!='recent':return None
    fd=os.open(root/'.music-watch.lock',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        if not _private_regular(fd) or _unlocked(fd):return None
        token=os.read(fd,33).decode('ascii')
        return token if TOKEN.fullmatch(token) else None
    finally:os.close(fd)


def request(root: Path, operation: str, path: str, *, timeout: float=120) -> bool:
    """Ask the currently locked, recent watcher; fail closed on any uncertainty."""
    if operation not in OPERATIONS:return False
    try:
        path=acestep_settings.clean_path(path);token=_identity(root)
        if token is None:return False
        endpoint=socket_path(root,token)
        directory=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            root_info=os.fstat(directory)
            if root_info.st_uid!=os.getuid() or root_info.st_mode & 0o077:return False
            info=os.stat(endpoint.name,dir_fd=directory,follow_symlinks=False)
            if (not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077):return False
            payload=json.dumps({'operation':operation,'root':path,'instance':token},ensure_ascii=False,separators=(',',':')).encode()+b'\n'
            if len(payload)>MAX_REQUEST:return False
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
                connection.settimeout(timeout);connection.connect(f'/proc/self/fd/{directory}/{endpoint.name}')
                _pid,uid,_gid=struct.unpack('3i',connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize('3i')))
                if uid!=os.getuid():return False
                connection.sendall(payload);value=_message(connection,MAX_REPLY)
        finally:os.close(directory)
        return (type(value) is dict and set(value)=={'instance','ok'} and value['instance']==token
                and value['ok'] is True and _identity(root)==token)
    except (OSError,ValueError,TypeError,UnicodeError,RecursionError,struct.error,acestep_settings.SettingsError):
        return False
