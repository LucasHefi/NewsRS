"""Bounded amplitude summaries with optional persistent per-profile caching."""
from collections import OrderedDict
from array import array
from contextlib import contextmanager
import ctypes
import hashlib
import json
import math
import os
import secrets
import stat
import sys
from threading import Lock, Semaphore
import wave

from newsrs.music_encoding import _BLOCK, _Info, _MAX_FRAMES, _library, _soundfile

_cache = OrderedDict()
_lock = Lock()
_flights = {}
_decoders = Semaphore(2)
_BINS = 256


@contextmanager
def _wav_samples(fd: int):
    os.lseek(fd, 0, os.SEEK_SET)
    with os.fdopen(os.dup(fd), 'rb') as stream, wave.open(stream, 'rb') as source:
        if source.getsampwidth() != 2 or source.getcomptype() != 'NONE':
            raise OSError('Nepodporovaný formát WAV.')
        yield source


def envelope(fd: int, signature: tuple, audio_format: str = 'wav', cache_dir=None) -> list[float]:
    # A cached result should never wait behind an unrelated decode. Requests
    # for the same version share one lock; at most two files decode at once.
    with _lock:
        if signature in _cache:
            _cache.move_to_end(signature)
            return _cache[signature]
        flight = _flights.setdefault(signature, [Lock(), 0])
        flight[1] += 1
    try:
        with flight[0]:
            with _lock:
                if signature in _cache:
                    _cache.move_to_end(signature)
                    return _cache[signature]
            result = _read_disk_cache(cache_dir, signature)
            if result is None:
                with _decoders:
                    result = _decode(fd, signature, audio_format)
                _write_disk_cache(cache_dir, signature, result)
            with _lock:
                _cache[signature] = result
                while len(_cache) > 128:
                    _cache.popitem(last=False)
            return result
    finally:
        with _lock:
            flight[1] -= 1
            if flight[1] == 0:
                del _flights[signature]


def _cache_name(signature):
    encoded = json.dumps(signature, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return hashlib.sha256(encoded).hexdigest() + '.json'


@contextmanager
def _cache_directory(path, create=False):
    # dir_fd and O_NOFOLLOW keep cache files from following arbitrary links.
    if path is None or sys.platform == 'win32':
        yield None
        return
    try:
        if create:
            try:
                os.mkdir(path, 0o700)
            except FileExistsError:
                pass
        directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        yield None
        return
    try:
        yield directory
    finally:
        os.close(directory)


def _read_disk_cache(path, signature):
    try:
        with _cache_directory(path) as directory:
            if directory is None:
                return None
            fd = os.open(_cache_name(signature), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, 'rb') as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
                    return None
                peaks = json.loads(source.read(4097))
            if not isinstance(peaks, list) or len(peaks) != _BINS or not all(
                type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1 for value in peaks
            ):
                return None
            return peaks
    except (OSError, ValueError, TypeError, UnicodeError):
        return None


def _write_disk_cache(path, signature, peaks):
    try:
        with _cache_directory(path, create=True) as directory:
            if directory is None:
                return
            temporary = '.tmp-' + secrets.token_hex(16)
            try:
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
                with os.fdopen(fd, 'wb') as output:
                    output.write(json.dumps(peaks, separators=(',', ':')).encode('ascii'))
                os.replace(temporary, _cache_name(signature), src_dir_fd=directory, dst_dir_fd=directory)
            finally:
                try:
                    os.unlink(temporary, dir_fd=directory)
                except FileNotFoundError:
                    pass
            entries = []
            for name in os.listdir(directory):
                if len(name) != 69 or not name.endswith('.json') or any(c not in '0123456789abcdef' for c in name[:64]):
                    continue
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if stat.S_ISREG(info.st_mode):
                    entries.append((info.st_mtime_ns, name))
            for _, name in sorted(entries)[:-128]:
                try:
                    os.unlink(name, dir_fd=directory)
                except FileNotFoundError:
                    pass
    except (OSError, ValueError, TypeError):
        # The cache is optional: storage errors must not stop playback.
        return


def _decode(fd: int, signature: tuple, audio_format: str) -> list[float]:
    peaks = [0] * _BINS
    info = _Info()
    if _library() is None and audio_format == 'wav':
        with _wav_samples(fd) as source:
            info.frames, info.channels = source.getnframes(), source.getnchannels()
            if not 0 < info.frames <= _MAX_FRAMES or info.channels not in (1, 2):
                raise OSError('Nepodporované parametry zvuku.')
            position = 0
            while position < info.frames:
                count = min(_BLOCK, info.frames - position)
                raw = source.readframes(count)
                if len(raw) != count * info.channels * 2:
                    raise OSError('Zvukový soubor je neúplný.')
                samples = array('h'); samples.frombytes(raw)
                if sys.byteorder != 'little': samples.byteswap()
                _accumulate(peaks, samples, position, count, info.frames, info.channels)
                position += count
    else:
        with _soundfile(fd, 0x10, info) as (library, source):
            if not 0 < info.frames <= _MAX_FRAMES or info.channels not in (1, 2):
                raise OSError('Nepodporované parametry zvuku.')
            samples = (ctypes.c_short * (_BLOCK * info.channels))()
            position = 0
            while position < info.frames:
                count = min(_BLOCK, info.frames - position)
                if library.sf_readf_short(source, samples, count) != count:
                    raise OSError('Zvukový soubor je neúplný.')
                _accumulate(peaks, samples, position, count, info.frames, info.channels)
                position += count
            if library.sf_error(source):
                raise OSError('Zvukový soubor nelze přečíst.')
    after = os.fstat(fd)
    if signature[:5] != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise OSError('Zvukový soubor se změnil.')
    return [round(peak / 32768, 6) for peak in peaks]


def _accumulate(peaks, samples, position, count, frames, channels):
    offset = 0
    while offset < count:
        index = min(_BINS - 1, (position + offset) * _BINS // frames)
        boundary = ((index + 1) * frames + _BINS - 1) // _BINS
        end = min(count, boundary - position)
        segment = samples[offset * channels:end * channels]
        peaks[index] = max(peaks[index], max(segment), -min(segment))
        offset = end
