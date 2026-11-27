"""Flatpak client for the user-session audio helper."""
from base64 import b64encode
from contextlib import contextmanager, suppress
import json
import os
import socket
from struct import unpack

from newsrs.linux_pulse import PulseError, PulseUnavailable, Sink

SOCKET = 'newsrs-audio/bridge.sock'
MAX_MESSAGE = 128 * 1024
MAX_PCM = 76800
VERSION = 1
PEER = '3i'
UNAVAILABLE = 'Pomocník NewsRS pro zvuk není dostupný. Spusťte službu newsrs-audio.socket a zkontrolujte oprávnění Flatpaku.'


def send(sock, data):
    message = json.dumps(data, ensure_ascii=True, separators=(',', ':')).encode()
    if len(message) >= MAX_MESSAGE:
        raise ValueError('Audio helper message too large')
    sock.sendall(message + b'\n')


def receive(reader):
    message = reader.readline(MAX_MESSAGE)
    if not message:
        raise EOFError
    if not message.endswith(b'\n'):
        raise ValueError('Incomplete audio helper message')
    return json.loads(message)


def same_user(sock):
    _, uid, _ = unpack(PEER, sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return uid == os.getuid()


class Bridge:
    def __init__(self, runtime):
        self.path = runtime / SOCKET

    def __enter__(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        try:
            self.sock.connect(os.fspath(self.path))
            if not same_user(self.sock):
                raise PulseUnavailable(UNAVAILABLE)
            self.reader = self.sock.makefile('rb')
            try:
                if self.call('hello', VERSION) != VERSION:
                    raise PulseUnavailable('Aktualizujte pomocníka NewsRS pro zvuk.')
            except BaseException:
                self.reader.close()
                raise
        except (OSError, ValueError) as error:
            self.sock.close()
            raise PulseUnavailable(UNAVAILABLE) from error
        except BaseException:
            self.sock.close()
            raise
        return self

    def __exit__(self, *_):
        self.reader.close()
        self.sock.close()

    def call(self, command, *args):
        try:
            send(self.sock, [command, *args])
            ok, result = receive(self.reader)
        except (OSError, ValueError, EOFError, TypeError) as error:
            raise PulseUnavailable(UNAVAILABLE) from error
        if ok == 'unavailable':
            raise PulseUnavailable(result)
        if ok != 'ok':
            raise PulseError(result)
        return result

    def sinks(self):
        return [Sink(**device) for device in self.call('sinks')]

    def provision(self):
        self.call('provision')

    @contextmanager
    def playback(self, sink, *, monitoring=False):
        self.call('open', sink.name, sink.index, monitoring)
        try:
            yield BridgePlayback(self, sink)
        finally:
            # The connection belongs to one operation. EOF releases the host stream.
            with suppress(OSError):
                self.sock.shutdown(socket.SHUT_WR)


class BridgePlayback:
    def __init__(self, bridge, sink):
        self.bridge = bridge
        self.sink = sink
        self.position = None

    def write(self, pcm):
        for start in range(0, len(pcm), MAX_PCM):
            encoded = b64encode(pcm[start:start + MAX_PCM]).decode('ascii')
            self.position = self.bridge.call('write', encoded)

    def played_seconds(self):
        return self.position

    def drain(self, *, cancelled=None):
        if cancelled is None or not cancelled():
            self.bridge.call('drain')
