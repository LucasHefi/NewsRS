import io
import sys
from types import SimpleNamespace

import pytest

from newsrs.pipe_framing import read_frame, write_frame
from newsrs import windows_audio_pipe_server as module


def connected():
    server = module.WindowsAudioPipeServer.__new__(module.WindowsAudioPipeServer)
    server.pipe = 42
    server._peer = 73
    return server


def test_peer_is_rechecked_after_request_is_read(monkeypatch):
    data = io.BytesIO()
    write_frame(data.write, {'operation': 'playlist'})
    data.seek(0)
    monkeypatch.setitem(sys.modules, 'win32file', SimpleNamespace(ReadFile=lambda _pipe, size: (0, data.read(size))))
    checks = []
    monkeypatch.setattr(module, 'require_pipe_peer', lambda pipe, process, **kwargs: checks.append((pipe, process, kwargs)))
    assert connected().receive() == {'operation': 'playlist'}
    assert len(checks) == 2 and all(item[:2] == (42, 73) for item in checks)


def test_request_is_not_returned_if_peer_disappears_during_read(monkeypatch):
    data = io.BytesIO()
    write_frame(data.write, {'operation': 'playlist'})
    data.seek(0)
    monkeypatch.setitem(sys.modules, 'win32file', SimpleNamespace(ReadFile=lambda _pipe, size: (0, data.read(size))))
    checks = []
    def peer(*args, **kwargs):
        checks.append(1)
        if len(checks) == 2: raise OSError('peer exited')
    monkeypatch.setattr(module, 'require_pipe_peer', peer)
    with pytest.raises(OSError, match='peer exited'):
        connected().receive()


def test_relay_rechecks_peer_before_sending(monkeypatch):
    output = io.BytesIO()
    monkeypatch.setitem(sys.modules, 'win32file', SimpleNamespace(WriteFile=lambda _pipe, data: (0, output.write(data))))
    checks = []
    monkeypatch.setattr(module, 'require_pipe_peer', lambda *args, **kwargs: checks.append(True))
    async def relay(_app, request, emit):
        emit({'received': request['operation']})
    monkeypatch.setattr(module, 'relay', relay)
    connected().respond(None, {'operation': 'playlist'})
    output.seek(0)
    assert checks == [True] and read_frame(output.read) == {'received': 'playlist'}


def test_closed_session_rejects_requests():
    server = connected()
    server.pipe = None
    with pytest.raises(OSError): server.respond(None, {})
