"""Lossless storage for the validated stereo PCM produced by music workers."""
from contextlib import contextmanager, nullcontext
import ctypes as c
from functools import lru_cache
import os
from typing import Literal
import wave

from newsrs.yue_worker import MAX_WAV_BYTES

AudioFormat = Literal['wav', 'flac']
MEDIA_TYPE = {'wav': 'audio/wav', 'flac': 'audio/flac'}
_FLAC_PCM16 = 0x170002
_MAX_FRAMES = (MAX_WAV_BYTES - 44) // 4
_BLOCK = 16_384


class _Info(c.Structure):
    _fields_ = [('frames', c.c_int64), ('samplerate', c.c_int), ('channels', c.c_int),
                ('format', c.c_int), ('sections', c.c_int), ('seekable', c.c_int)]


@lru_cache(maxsize=1)
def _library():
    names = ('libsndfile-1.dll', 'sndfile.dll') if os.name == 'nt' else ('libsndfile.so.1', 'libsndfile.1.dylib')
    for name in names:
        try:
            library = c.CDLL(name)
        except OSError:
            continue
        library.sf_open_fd.argtypes = [c.c_int, c.c_int, c.POINTER(_Info), c.c_int]
        library.sf_open_fd.restype = c.c_void_p
        library.sf_close.argtypes = [c.c_void_p]
        library.sf_close.restype = c.c_int
        for function in (library.sf_readf_short, library.sf_writef_short):
            function.argtypes = [c.c_void_p, c.POINTER(c.c_short), c.c_int64]
            function.restype = c.c_int64
        library.sf_error.argtypes = [c.c_void_p]
        library.sf_error.restype = c.c_int
        library.sf_format_check.argtypes = [c.POINTER(_Info)]
        library.sf_format_check.restype = c.c_int
        if library.sf_format_check(c.byref(_Info(0, 48000, 2, _FLAC_PCM16))):
            return library
    return None


def flac_available() -> bool:
    return _library() is not None


def audio_name(identifier: str, encoding: AudioFormat) -> str:
    if encoding not in MEDIA_TYPE:
        raise ValueError('Neplatný formát zvuku.')
    return f'{identifier}.{encoding}'


@contextmanager
def _soundfile(fd, mode, info):
    library = _library()
    if library is None:
        raise OSError('Kodek FLAC není dostupný.')
    os.lseek(fd, 0, os.SEEK_SET)
    handle = library.sf_open_fd(fd, mode, c.byref(info), 0)
    if not handle:
        raise OSError('Zvukový soubor nelze otevřít kodekem FLAC.')
    try:
        yield library, handle
    finally:
        if library.sf_close(handle):
            raise OSError('Kodek nedokončil zvukový soubor.')


def encode_flac(source_fd: int, output_fd: int, frames: int, checkpoint) -> None:
    if not 0 < frames <= _MAX_FRAMES:
        raise OSError('Nepodporovaná délka zvuku FLAC.')
    with (_soundfile(source_fd, 0x10, _Info()) as (library, source),
          _soundfile(output_fd, 0x20, _Info(0, 48000, 2, _FLAC_PCM16)) as (_, output)):
        samples = (c.c_short * (_BLOCK * 2))()
        remaining = frames
        while remaining:
            count = min(remaining, _BLOCK)
            if (library.sf_readf_short(source, samples, count) != count
                    or library.sf_writef_short(output, samples, count) != count):
                raise OSError('Převod do FLAC nedokončil všechny vzorky.')
            remaining -= count
            checkpoint()
        if library.sf_readf_short(source, samples, 1) != 0 or library.sf_error(source):
            raise OSError('Výstupní délka neodpovídá původnímu zvuku.')


def decode_flac(source_fd: int, output, frames: int | None = None) -> int:
    """Verify FLAC geometry and write identical 16-bit samples as a WAV stream."""
    if output is not None:
        output.seek(0)
    info = _Info()
    with _soundfile(source_fd, 0x10, info) as (library, source):
        if ((info.format, info.samplerate, info.channels) != (_FLAC_PCM16, 48000, 2)
                or not 0 < info.frames <= _MAX_FRAMES or (frames is not None and info.frames != frames)):
            raise OSError('Neplatné parametry zvuku FLAC.')
        with (wave.open(output, 'wb') if output is not None else nullcontext()) as pcm:
            if pcm is not None:
                pcm.setparams((2, 2, 48000, info.frames, 'NONE', 'not compressed'))
            samples = (c.c_short * (_BLOCK * 2))()
            remaining = info.frames
            while remaining:
                count = min(remaining, _BLOCK)
                if library.sf_readf_short(source, samples, count) != count:
                    raise OSError('Soubor FLAC neobsahuje všechny vzorky.')
                if pcm is not None:
                    pcm.writeframesraw(c.string_at(samples, count * 4))
                remaining -= count
            if library.sf_readf_short(source, samples, 1) != 0 or library.sf_error(source):
                raise OSError('Zvuk FLAC obsahuje neplatná data.')
    return info.frames


def ensure_audio_format_columns(execute):
    for table in ('generation_jobs', 'music_artifacts'):
        if not execute("SELECT 1 FROM pragma_table_info(?) WHERE name='audio_format'", (table,)).fetchone():
            execute(f"ALTER TABLE {table} ADD COLUMN audio_format TEXT NOT NULL DEFAULT 'wav' "
                    "CHECK (audio_format IN ('wav', 'flac'))")
