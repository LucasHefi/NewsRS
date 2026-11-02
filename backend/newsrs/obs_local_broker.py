"""Opt-in Linux-only read-only OBS snapshot broker over a private Unix socket.

This experimental process is independent of the main API. It never accepts an
OBS address, password or arbitrary OBS request from a socket client.
"""
import argparse
import asyncio
import getpass
import json
import os
from pathlib import Path
import signal
import socket
import struct
import sys
import tempfile
import warnings

from newsrs.obs_status import CheckInput, ObsProblem, get_snapshot

MAX_LINE = 1024
MAX_OUTPUT = 1024 * 1024
MAX_CLIENTS = 2


class Broker:
    def __init__(self, port: int, password: str):
        self.port = port
        self.password = password
        self.active = 0
        self.tasks: set[asyncio.Task] = set()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        task = asyncio.current_task()
        self.tasks.add(task)
        counted = False
        try:
            peer = writer.get_extra_info('socket')
            try:
                credentials = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
                _pid, uid, _gid = struct.unpack('3i', credentials)
            except (AttributeError, OSError, struct.error):
                return
            if uid != os.getuid():
                return
            if self.active >= MAX_CLIENTS:
                await self._write(writer, {'ok': False, 'error': 'busy'})
                return
            self.active += 1
            counted = True
            try:
                raw = await asyncio.wait_for(reader.readline(), 3)
                if len(raw) > MAX_LINE or not raw.endswith(b'\n'):
                    raise ValueError('invalid request')
                value = json.loads(raw)
                if type(value) is not dict or value != {'operation': 'snapshot'}:
                    raise ValueError('invalid request')
            except (ValueError, UnicodeError, RecursionError, asyncio.TimeoutError):
                await self._write(writer, {'ok': False, 'error': 'invalid_request'})
                return
            try:
                snapshot = await get_snapshot(self.port, self.password)
            except ObsProblem as exc:
                await self._write(writer, {'ok': False, 'error': exc.code})
                return
            except Exception:
                await self._write(writer, {'ok': False, 'error': 'unavailable'})
                return
            await self._write(writer, {'ok': True, 'snapshot': snapshot})
        except (OSError, ConnectionError, asyncio.TimeoutError):
            pass
        finally:
            if counted:
                self.active -= 1
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
            self.tasks.discard(task)

    @staticmethod
    async def _write(writer: asyncio.StreamWriter, value: dict):
        data = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n'
        if len(data) > MAX_OUTPUT:
            data = b'{"ok":false,"error":"invalid_response"}\n'
        writer.write(data)
        await asyncio.wait_for(writer.drain(), 3)


async def serve(port: int, password: str):
    if not hasattr(socket, 'SO_PEERCRED') or not hasattr(os, 'getuid'):
        raise RuntimeError('Tato experimentální služba vyžaduje Linux SO_PEERCRED.')
    broker = Broker(port, password)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    with tempfile.TemporaryDirectory(prefix='newsrs-obs-') as directory:
        path = Path(directory) / 'status.sock'
        server = await asyncio.start_unix_server(broker.handle, path=str(path), limit=MAX_LINE + 1, backlog=4)
        os.chmod(path, 0o600)
        try:
            print(json.dumps({'socket': str(path)}), flush=True)
            await stop.wait()
        finally:
            server.close()
            await server.wait_closed()
            for task in list(broker.tasks):
                task.cancel()
            await asyncio.gather(*list(broker.tasks), return_exceptions=True)
            loop.remove_signal_handler(signal.SIGTERM)


def main():
    parser = argparse.ArgumentParser(description='Experimentální místní čtecí služba pro stav OBS.')
    parser.add_argument('--port', type=int, default=4455)
    args = parser.parse_args()
    try:
        if sys.stdin.isatty():
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                password = getpass.getpass('Heslo obs-websocket: ')
        else:
            line = sys.stdin.buffer.readline(4098)
            if not line.endswith(b'\n') or len(line) > 4097:
                raise ValueError('invalid password')
            password = line[:-1].decode('utf-8')
        settings = CheckInput(port=args.port, password=password)
    except (ValueError, UnicodeError, EOFError, OSError, getpass.GetPassWarning):
        print('Neplatný port nebo heslo.', file=sys.stderr)
        return 2
    try:
        asyncio.run(serve(settings.port, settings.password.get_secret_value()))
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError):
        print('Místní službu se nepodařilo spustit.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
