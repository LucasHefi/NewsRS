"""Private Windows named-pipe session for the scoped audio ASGI application.

The owner creates the pipe before starting its cooperative child, connects it
to that child's retained process handle, and closes the pipe on shutdown. The
session authenticates the peer before and after every request read. It does
not launch a child, isolate native code, or permit unauthenticated listeners.
"""
import asyncio
import sys
import uuid

from newsrs.pipe_framing import read_frame, write_frame
from newsrs.windows_audio_pipe_api import relay
from newsrs.windows_pipe_peer import require_pipe_peer


class WindowsAudioPipeServer:
    def __init__(self):
        if sys.platform != 'win32':
            raise OSError('Windows audio pipe requires Windows')
        import pywintypes
        import win32api
        import win32con
        import win32pipe
        import win32security

        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            sid = win32security.ConvertSidToStringSid(
                win32security.GetTokenInformation(token, win32security.TokenUser)[0])
        finally:
            token.Close()
        security = pywintypes.SECURITY_ATTRIBUTES()
        security.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            'D:P(A;;GA;;;' + sid + ')(A;;GA;;;SY)', win32security.SDDL_REVISION_1)
        self.name = r'\\.\pipe\newsrs-audio-' + uuid.uuid4().hex
        self.pipe = win32pipe.CreateNamedPipe(
            self.name, win32pipe.PIPE_ACCESS_DUPLEX | 0x00080000,
            win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT | 8,
            1, 4096, 4096, 1000, security)
        self._peer = None

    def connect(self, process_handle):
        import pywintypes
        import win32pipe
        if self.pipe is None or self._peer is not None:
            raise OSError('Pipe cannot be connected')
        try:
            win32pipe.ConnectNamedPipe(self.pipe, None)
        except pywintypes.error as error:
            if error.winerror != 535: raise
        require_pipe_peer(int(self.pipe), int(process_handle), peer='client')
        self._peer = process_handle

    def receive(self):
        import win32file
        if self.pipe is None or self._peer is None:
            raise OSError('Pipe is not connected')
        require_pipe_peer(int(self.pipe), int(self._peer), peer='client')
        request = read_frame(lambda size: win32file.ReadFile(self.pipe, size)[1])
        require_pipe_peer(int(self.pipe), int(self._peer), peer='client')
        return request

    def send(self, value):
        import win32file
        if self.pipe is None or self._peer is None:
            raise OSError('Pipe is not connected')
        def write(data):
            error, written = win32file.WriteFile(self.pipe, data)
            if error: raise OSError('Windows pipe write did not complete')
            return written
        write_frame(write, value)

    def respond(self, app, request):
        if self.pipe is None or self._peer is None:
            raise OSError('Pipe is not connected')
        require_pipe_peer(int(self.pipe), int(self._peer), peer='client')
        asyncio.run(relay(app, request, self.send))

    def close(self):
        pipe, self.pipe = self.pipe, None
        self._peer = None
        if pipe is not None:
            pipe.Close()

    def __enter__(self): return self
    def __exit__(self, *_args): self.close()
