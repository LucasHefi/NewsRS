"""Bounded client for an already authenticated, private audio pipe.

This class does not create a pipe or authenticate either process. A caller must
verify the peer and retain the process handle for the whole session. Operations
are serial; concurrent callers wait briefly for the current response. A failed
or abandoned response invalidates the session.
"""
import base64
import binascii
from dataclasses import dataclass
import re
import threading
from typing import Callable

from newsrs.pipe_framing import read_frame, write_frame
from newsrs.windows_audio_pipe_api import (CHUNK_BYTES, MAX_AUDIO_BYTES, MAX_JSON_BYTES,
                                           PipeRequestError, _request)

_ALLOWED_HEADERS = {'content-type', 'content-length', 'etag', 'content-range', 'x-newsrs-playback-error'}


@dataclass(frozen=True)
class PipeResponse:
    status: int
    headers: dict[str, str]
    body_bytes: int


class AudioPipeClient:
    def __init__(self, read: Callable[[int], bytes], write: Callable[[bytes], int]):
        self._read, self._write = read, write
        self._lock = threading.Lock()
        self._usable = True

    def request(self, message: dict, consume: Callable[[bytes], None]) -> PipeResponse:
        """Stream a response; the consumer must discard partial data on failure."""
        if not self._lock.acquire(timeout=8):
            raise PipeRequestError('Another pipe request did not finish in time')
        started = False
        try:
            if not self._usable:
                raise PipeRequestError('Pipe session is no longer usable')
            operation, method, _, _, _ = _request(message)
            if not callable(consume):
                raise PipeRequestError('A response consumer is required')
            started = True
            write_frame(self._write, message)
            response = read_frame(self._read)
            if set(response) != {'status', 'headers'} or type(response['status']) is not int or not 100 <= response['status'] <= 599:
                raise PipeRequestError('Invalid response status')
            headers = response['headers']
            if not isinstance(headers, dict) or set(headers) - _ALLOWED_HEADERS:
                raise PipeRequestError('Invalid response headers')
            if any(not isinstance(value, str) or len(value) > 1024 or '\r' in value or '\n' in value for value in headers.values()):
                raise PipeRequestError('Invalid response headers')
            limit = MAX_AUDIO_BYTES if operation in ('audio', 'audio_head') else MAX_JSON_BYTES
            length = headers.get('content-length')
            if length is not None:
                if not re.fullmatch(r'[0-9]{1,9}', length) or int(length) > limit:
                    raise PipeRequestError('Invalid response length')
                length = int(length)
            total = 0
            while True:
                frame = read_frame(self._read)
                if set(frame) != {'data', 'end'} or not isinstance(frame['data'], str) or type(frame['end']) is not bool:
                    raise PipeRequestError('Invalid response frame')
                try:
                    data = base64.b64decode(frame['data'], validate=True)
                except (ValueError, binascii.Error):
                    raise PipeRequestError('Invalid response encoding') from None
                if frame['end']:
                    if data:
                        raise PipeRequestError('Invalid final response frame')
                    break
                if not data or len(data) > CHUNK_BYTES or method == 'HEAD':
                    raise PipeRequestError('Invalid response chunk')
                total += len(data)
                if total > limit or (length is not None and total > length):
                    raise PipeRequestError('Response exceeds declared length')
                consume(data)
            if method != 'HEAD' and length is not None and total != length:
                raise PipeRequestError('Response ended before declared length')
            return PipeResponse(response['status'], dict(headers), total)
        except BaseException:
            if started:
                self._usable = False
            raise
        finally:
            self._lock.release()
