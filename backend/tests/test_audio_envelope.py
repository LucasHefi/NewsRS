import os
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Lock
import wave

import pytest

import newsrs.audio_envelope as audio_envelope
from newsrs.audio_envelope import envelope
from newsrs.music_encoding import encode_flac, flac_available


@pytest.mark.skipif(not flac_available(), reason='libsndfile unavailable')
def test_envelope_wav_flac_silence_and_changed_signature(tmp_path):
    wav_path = tmp_path / 'input.wav'
    with wave.open(str(wav_path), 'wb') as output:
        output.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        output.writeframes(b'\0\0\0\0' * 512 + b'\0\x40\0\xc0' * 512)
    flac_path = tmp_path / 'input.flac'
    wav_fd = os.open(wav_path, os.O_RDONLY)
    flac_fd = os.open(flac_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        encode_flac(wav_fd, flac_fd, 1024, lambda: None)
        def read(fd):
            info = os.fstat(fd)
            signature = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, 'test', 1)
            return envelope(fd, signature)
        wav_peaks = read(wav_fd)
        assert len(wav_peaks) == 256
        assert wav_peaks[:128] == [0] * 128
        assert wav_peaks[128:] == [.5] * 128
        assert read(flac_fd) == wav_peaks
        with wave.open(str(wav_path), 'wb') as output:
            output.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
            output.writeframes(b'\0\0\0\0' * 1024)
        assert read(wav_fd) == [0] * 256
    finally:
        os.close(wav_fd)
        os.close(flac_fd)


def test_wav_envelope_without_optional_soundfile(tmp_path, monkeypatch):
    path = tmp_path / 'sample.wav'
    with wave.open(str(path), 'wb') as output:
        output.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
        output.writeframes(b'\0\0' * 256 + b'\0\x40' * 256)
    fd = os.open(path, os.O_RDONLY)
    try:
        info = os.fstat(fd)
        signature = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, 'fallback', 1)
        monkeypatch.setattr('newsrs.audio_envelope._library', lambda: None)
        peaks = envelope(fd, signature, 'wav')
        assert peaks[:128] == [0] * 128
        assert peaks[128:] == [.5] * 128
    finally:
        os.close(fd)


def test_envelopes_coalesce_per_file_without_blocking_other_files_or_cache(monkeypatch):
    from newsrs import audio_envelope as module
    started_a, started_b, release = Event(), Event(), Event()
    calls = []
    calls_lock = Lock()
    key_a, key_b, key_cached = ('test-a',), ('test-b',), ('test-cached',)
    with module._lock:
        module._cache[key_cached] = [0.25]

    def decode(_fd, signature, _format):
        with calls_lock:
            calls.append(signature)
        (started_a if signature == key_a else started_b).set()
        if not release.wait(5):
            raise TimeoutError('Test did not release decoder')
        return [0.5 if signature == key_a else 0.75]

    monkeypatch.setattr(module, '_decode', decode)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            first = pool.submit(envelope, -1, key_a)
            assert started_a.wait(2)
            duplicate = pool.submit(envelope, -1, key_a)
            other = pool.submit(envelope, -1, key_b)
            assert started_b.wait(2), 'A different file must be able to start decoding'
            cached = pool.submit(envelope, -1, key_cached)
            assert cached.result(timeout=2) == [0.25]
            release.set()
            assert first.result(timeout=2) == duplicate.result(timeout=2) == [0.5]
            assert other.result(timeout=2) == [0.75]
        assert calls.count(key_a) == calls.count(key_b) == 1
        with module._lock:
            assert key_a not in module._flights and key_b not in module._flights
    finally:
        release.set()
        with module._lock:
            for key in (key_a, key_b, key_cached):
                module._cache.pop(key, None)


def test_failed_envelope_decode_can_be_retried(monkeypatch):
    from newsrs import audio_envelope as module
    key = ('test-retry',)
    calls = 0

    def decode(_fd, _signature, _format):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError('synthetic decode failure')
        return [0.5]

    monkeypatch.setattr(module, '_decode', decode)
    try:
        with pytest.raises(OSError, match='synthetic decode failure'):
            envelope(-1, key)
        assert envelope(-1, key) == [0.5]
        assert calls == 2
        with module._lock:
            assert key not in module._flights
    finally:
        with module._lock:
            module._cache.pop(key, None)


def test_parallel_envelope_decoding_is_limited(monkeypatch):
    from newsrs import audio_envelope as module
    started = [Event(), Event(), Event()]
    release = Event()
    keys = [('test-limit', index) for index in range(3)]

    def decode(_fd, signature, _format):
        started[signature[1]].set()
        if not release.wait(5):
            raise TimeoutError('Test did not release decoders')
        return [0.5]

    monkeypatch.setattr(module, '_decode', decode)
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(envelope, -1, key) for key in keys]
            assert started[0].wait(2) and started[1].wait(2)
            assert not started[2].wait(0.25), 'Only two files may decode concurrently'
            release.set()
            assert all(future.result(timeout=2) == [0.5] for future in futures)
            assert started[2].is_set()
    finally:
        release.set()
        with module._lock:
            for key in keys:
                module._cache.pop(key, None)


def test_disk_cache_survives_memory_reset_and_rejects_corruption(tmp_path, monkeypatch):
    from newsrs import audio_envelope as module
    key = ('persisted-test', 1)
    cache_dir = tmp_path / 'cache'
    calls = []

    def decode(_fd, _signature, _format):
        calls.append(True)
        return [0.5] * 256

    monkeypatch.setattr(module, '_decode', decode)
    try:
        assert envelope(-1, key, cache_dir=cache_dir) == [0.5] * 256
        cached_file = cache_dir / module._cache_name(key)
        assert cached_file.is_file()
        with module._lock:
            module._cache.clear()
        assert envelope(-1, key, cache_dir=cache_dir) == [0.5] * 256
        assert len(calls) == 1
        cached_file.write_text('[1, 2, 3]')
        with module._lock:
            module._cache.clear()
        assert envelope(-1, key, cache_dir=cache_dir) == [0.5] * 256
        assert len(calls) == 2
    finally:
        with module._lock:
            module._cache.pop(key, None)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX no-follow cache protection')
def test_disk_cache_rejects_symlink_and_preserves_target(tmp_path, monkeypatch):
    from newsrs import audio_envelope as module
    key = ('symlink-test', 1)
    cache_dir = tmp_path / 'cache'
    cache_dir.mkdir()
    target = tmp_path / 'do-not-modify'
    target.write_text('untouched')
    (cache_dir / module._cache_name(key)).symlink_to(target)
    monkeypatch.setattr(module, '_decode', lambda *_: [0.25] * 256)
    try:
        assert envelope(-1, key, cache_dir=cache_dir) == [0.25] * 256
        assert target.read_text() == 'untouched'
        assert not (cache_dir / module._cache_name(key)).is_symlink()
    finally:
        with module._lock:
            module._cache.pop(key, None)


@pytest.mark.skipif(os.name == 'nt', reason='Disk cache is currently POSIX only')
def test_disk_cache_is_bounded_and_unavailable_cache_falls_back(tmp_path, monkeypatch):
    from newsrs import audio_envelope as module
    cache_dir = tmp_path / 'cache'
    for index in range(132):
        module._write_disk_cache(cache_dir, ('limit', index), [0.5] * 256)
    assert len(list(cache_dir.glob('*.json'))) == 128
    forbidden = tmp_path / 'not-a-directory'
    forbidden.write_text('preserve')
    key = ('unavailable-cache', 1)
    monkeypatch.setattr(module, '_decode', lambda *_: [0.75] * 256)
    try:
        assert envelope(-1, key, cache_dir=forbidden / 'cache') == [0.75] * 256
        assert forbidden.read_text() == 'preserve'
    finally:
        with module._lock:
            module._cache.pop(key, None)


@pytest.mark.skipif(os.name == 'nt', reason='Disk cache is currently POSIX only')
def test_disk_cache_survives_process_restart_and_invalidates_changed_audio(tmp_path):
    audio = tmp_path / 'track.wav'
    cache_dir = tmp_path / 'cache'

    def write_audio(sample):
        with wave.open(str(audio), 'wb') as output:
            output.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
            output.writeframes(sample * 512)

    script = '''
import json, os, sys
from pathlib import Path
import newsrs.audio_envelope as module
path, cache, mode = sys.argv[1:]
fd = os.open(path, os.O_RDONLY)
try:
    info = os.fstat(fd)
    signature = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, 'synthetic', 1)
    if mode == 'cache-only':
        def forbidden(*args): raise RuntimeError('unexpected decode')
        module._decode = forbidden
    print(json.dumps(module.envelope(fd, signature, 'wav', Path(cache))))
finally:
    os.close(fd)
'''

    def run(mode):
        # pytest may add the backend to its own import path without exporting
        # PYTHONPATH; the fresh interpreter must test that same implementation.
        backend = str(Path(audio_envelope.__file__).resolve().parent.parent)
        env = os.environ.copy()
        env['PYTHONPATH'] = os.pathsep.join(filter(None, (backend, env.get('PYTHONPATH', ''))))
        result = subprocess.run([sys.executable, '-c', script, str(audio), str(cache_dir), mode],
                                check=True, text=True, capture_output=True, timeout=15, env=env)
        return json.loads(result.stdout)

    write_audio(b'\0\x40')
    assert run('decode') == [0.5] * 256
    assert run('cache-only') == [0.5] * 256
    write_audio(b'\0\0')
    assert run('decode') == [0] * 256
    assert len(list(cache_dir.glob('*.json'))) == 2
