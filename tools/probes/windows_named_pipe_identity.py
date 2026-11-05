#!/usr/bin/env python3
"""Test Windows pipe peer PIDs on a disposable GitHub-hosted runner only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import uuid

if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
        or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
    raise SystemExit('Use only a disposable GitHub-hosted Windows runner.')

import ctypes
from ctypes import wintypes
import pywintypes
import win32api
import win32con
import win32file
import win32pipe
import win32security
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from newsrs.windows_pipe_peer import PipePeerError, require_pipe_peer

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
for function in ('GetNamedPipeServerProcessId', 'GetNamedPipeClientProcessId'):
    proc = getattr(kernel32, function)
    proc.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
    proc.restype = wintypes.BOOL


def peer_pid(handle, function):
    result = wintypes.ULONG()
    if not getattr(kernel32, function)(int(handle), ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    return result.value


def client():
    config = json.loads(sys.stdin.readline())
    handle = win32file.CreateFile(config['name'], win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                                  0, None, win32con.OPEN_EXISTING, 0, None)
    try:
        _, ready = win32file.ReadFile(handle, 1)
        if ready != b'R':
            raise RuntimeError('Missing readiness signal')
        try:
            expected = ctypes.c_void_p(-1).value if config['bad_server'] else config['server_handle']
            require_pipe_peer(int(handle), expected, peer='server')
        except PipePeerError:
            print(json.dumps({'server_rejected': True, 'sent': False}), flush=True)
            return
        win32file.WriteFile(handle, b'probe')
        _, response = win32file.ReadFile(handle, 32)
        print(json.dumps({'server_rejected': False, 'response': response.decode()}), flush=True)
    finally:
        handle.Close()


def roundtrip(mode):
    name = r'\\.\pipe\newsrs-test-' + uuid.uuid4().hex
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])
    finally:
        token.Close()
    security = pywintypes.SECURITY_ATTRIBUTES()
    security.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        'D:P(A;;GA;;;' + sid + ')(A;;GA;;;SY)', win32security.SDDL_REVISION_1)
    pipe = win32pipe.CreateNamedPipe(name, win32pipe.PIPE_ACCESS_DUPLEX | 0x00080000,  # FILE_FLAG_FIRST_PIPE_INSTANCE
        win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT | 8,
        1, 4096, 4096, 1000, security)  # 8 = PIPE_REJECT_REMOTE_CLIENTS
    process = None
    try:
        # A Windows venv executable may be a redirector that starts a different
        # process. Launch the base interpreter directly so Popen owns the peer.
        bootstrap = ("import runpy,site,sys; site.addsitedir(sys.argv.pop(1)); "
                     "sys.argv[0]=sys.argv.pop(1); runpy.run_path(sys.argv[0],run_name='__main__')")
        server_handle = win32api.OpenProcess(0x1000 | 0x100000, True, os.getpid())
        try:
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {'handle_list': [int(server_handle)]}
            process = subprocess.Popen([sys._base_executable, '-I', '-c', bootstrap,
                                        sysconfig.get_path('purelib'), __file__, '--client'], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                       close_fds=True, startupinfo=startup)
            inherited_server_handle = int(server_handle)
        finally:
            server_handle.Close()
        config = {'name': name, 'server_handle': inherited_server_handle, 'bad_server': mode == 'bad-server'}
        process.stdin.write(json.dumps(config) + '\n'); process.stdin.close(); process.stdin = None
        try:
            win32pipe.ConnectNamedPipe(pipe, None)
        except pywintypes.error as exc:
            if exc.winerror != 535:  # ERROR_PIPE_CONNECTED
                raise
        actual_client = peer_pid(pipe, 'GetNamedPipeClientProcessId')
        expected_client = process.pid + (1 if mode == 'bad-client' else 0)
        accepted = actual_client == expected_client
        if mode == 'valid':
            require_pipe_peer(int(pipe), int(process._handle), peer='client')
            try:
                # The current process is not the client connected to this pipe.
                require_pipe_peer(int(pipe), ctypes.c_void_p(-1).value, peer='client')
            except PipePeerError:
                pass
            else:
                raise RuntimeError('Incorrect process handle accepted')
            exited = subprocess.Popen([sys._base_executable, '-I', '-c', 'pass'])
            exited.wait(timeout=10)
            try:
                require_pipe_peer(int(pipe), int(exited._handle), peer='client')
            except PipePeerError:
                pass
            else:
                raise RuntimeError('Terminated process handle accepted')
        win32file.WriteFile(pipe, b'R')
        if mode == 'valid':
            if not accepted:
                raise RuntimeError('Expected child was not identified')
            _, data = win32file.ReadFile(pipe, 32)
            if data != b'probe':
                raise RuntimeError('Unexpected probe')
            win32file.WriteFile(pipe, b'accepted')
        elif mode == 'bad-client':
            if accepted:
                raise RuntimeError('Unexpected client accepted')
            win32file.WriteFile(pipe, b'rejected')
        output, errors = process.communicate(timeout=15)
        if process.returncode:
            raise RuntimeError('Child failed: ' + errors[-1000:])
        result = json.loads(output)
        if mode == 'bad-server' and result != {'server_rejected': True, 'sent': False}:
            raise RuntimeError('Client did not reject wrong server')
        if mode != 'bad-server' and result != {'server_rejected': False, 'response': 'accepted' if accepted else 'rejected'}:
            raise RuntimeError('Unexpected child response')
        return {'mode': mode, 'client_pid_matches': accepted, 'client': result,
                'held_handle_checked': mode == 'valid'}
    finally:
        pipe.Close()
        if process is not None and process.poll() is None:
            process.kill(); process.wait(timeout=10)


if __name__ == '__main__':
    if sys.argv[1:] == ['--client']:
        client()
    elif not sys.argv[1:]:
        print(json.dumps({'results': [roundtrip(mode) for mode in ('valid', 'bad-server', 'bad-client')]}), flush=True)
    else:
        raise SystemExit('Unexpected argument')
