"""Socket-activated host service limited to NewsRS playback and sink setup."""
from base64 import b64decode
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import asdict
import fcntl
import os
from pathlib import Path
import socket
import threading

from newsrs.linux_audio_bridge import MAX_PCM, VERSION, receive, same_user, send
from newsrs.linux_audio_devices import _ensure_virtual, _usable
from newsrs.linux_pulse import Connection, FRAME_BYTES, PulseError, PulseUnavailable

@contextmanager
def provisioning_lock(runtime):
    fd = os.open(runtime / 'newsrs-audio-output.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise PulseError('Jiná instance NewsRS právě nastavuje výstup. Zkuste akci znovu.') from error
        yield
    finally:
        os.close(fd)


def transact(peer, runtime):
    with peer, peer.makefile('rb') as reader, ExitStack() as stack:
        if not same_user(peer):
            return
        peer.settimeout(8)
        if receive(reader) != ['hello', VERSION]:
            send(peer, ['unavailable', 'Verze pomocníka NewsRS pro zvuk neodpovídá.'])
            return
        send(peer, ['ok', VERSION])
        pulse = None
        output = None
        while True:
            request = receive(reader)
            try:
                if pulse is None:
                    pulse = stack.enter_context(Connection(runtime / 'pulse/native'))
                    if 'PipeWire' not in pulse.server()[0]:
                        raise PulseUnavailable('Místní zvuková služba není PipeWire-Pulse.')
                match request:
                    case ['sinks'] if output is None:
                        result = [asdict(device) for device in pulse.sinks()]
                    case ['provision'] if output is None:
                        with provisioning_lock(runtime):
                            _ensure_virtual(pulse)
                        result = None
                    case ['open', str(name), int(index), bool(monitoring)] if output is None:
                        sink = next((item for item in pulse.sinks()
                                     if item.name == name and item.index == index and _usable(item)), None)
                        if sink is None or (monitoring and not sink.hardware):
                            raise PulseError('Vybraný zvukový výstup už není dostupný.')
                        output = stack.enter_context(pulse.playback(sink, monitoring=monitoring))
                        result = None
                    case ['write', str(encoded)] if output is not None:
                        pcm = b64decode(encoded, validate=True)
                        if not pcm or len(pcm) > MAX_PCM or len(pcm) % FRAME_BYTES:
                            raise ValueError('Invalid PCM')
                        output.write(pcm)
                        result = output.played_seconds()
                    case ['drain'] if output is not None:
                        output.drain()
                        result = None
                    case _:
                        raise ValueError('Invalid audio helper operation')
            except PulseUnavailable as error:
                send(peer, ['unavailable', str(error)])
                return
            except PulseError as error:
                send(peer, ['error', str(error)])
                return
            except ValueError:
                send(peer, ['error', 'Neplatný požadavek pomocníka NewsRS pro zvuk.'])
                return
            send(peer, ['ok', result])


def serve(listener, runtime):
    slots = threading.BoundedSemaphore(16)

    def handle(peer):
        try:
            with suppress(EOFError, OSError, ValueError):
                transact(peer, runtime)
        finally:
            slots.release()

    while True:
        peer, _ = listener.accept()
        if slots.acquire(blocking=False):
            threading.Thread(target=handle, args=(peer,), daemon=True).start()
        else:
            peer.close()


def main():
    if os.environ.get('LISTEN_PID') != str(os.getpid()) or os.environ.get('LISTEN_FDS') != '1':
        raise SystemExit('Spusťte pomocníka pomocí newsrs-audio.socket.')
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    with socket.socket(fileno=3) as listener:
        serve(listener, runtime)


if __name__ == '__main__':
    main()
