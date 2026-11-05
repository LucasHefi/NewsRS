"""Bounded JSON frames for local process communication.

Framing does not authenticate peers or protect the underlying transport. Callers
must authenticate both ends before sending credentials or application data.
"""
from collections.abc import Callable
import json
import math
import struct
from typing import Any

MAX_FRAME_BYTES = 16384


class FrameError(ValueError):
    """The stream ended prematurely or did not contain a valid bounded frame."""


def _read_exact(read: Callable[[int], bytes], size: int) -> bytes:
    output = bytearray()
    while len(output) < size:
        part = read(size - len(output))
        if not isinstance(part, bytes) or not part or len(part) > size - len(output):
            raise FrameError('Incomplete or invalid frame')
        output.extend(part)
    return bytes(output)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise FrameError('Duplicate JSON member')
        result[key] = value
    return result


def _invalid_number(_value):
    raise FrameError('Invalid JSON number')


def _finite_float(value):
    parsed = float(value)
    if not math.isfinite(parsed):
        raise FrameError('Invalid JSON number')
    return parsed


def read_frame(read: Callable[[int], bytes]) -> dict[str, Any]:
    length = struct.unpack('!I', _read_exact(read, 4))[0]
    if not 0 < length <= MAX_FRAME_BYTES:
        raise FrameError('Invalid frame length')
    raw = _read_exact(read, length)
    try:
        message = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object,
                             parse_constant=_invalid_number, parse_float=_finite_float)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise FrameError('Invalid JSON frame') from error
    if not isinstance(message, dict):
        raise FrameError('Frame must be a JSON object')
    return message


def write_frame(write: Callable[[bytes], int], message: dict[str, Any]) -> None:
    if not isinstance(message, dict):
        raise FrameError('Frame must be a JSON object')
    try:
        body = json.dumps(message, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')
    except (TypeError, ValueError, RecursionError) as error:
        raise FrameError('Invalid JSON frame') from error
    if len(body) > MAX_FRAME_BYTES:
        raise FrameError('Frame is too large')
    data = struct.pack('!I', len(body)) + body
    offset = 0
    while offset < len(data):
        count = write(data[offset:])
        if type(count) is not int or count <= 0 or count > len(data) - offset:
            raise FrameError('Incomplete or invalid frame write')
        offset += count
