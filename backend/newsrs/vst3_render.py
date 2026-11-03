"""Opt-in offline VST3 rendering of one stereo PCM WAV into a new file."""
from __future__ import annotations

import argparse
import hashlib
import math
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import sys
import time
import wave

from newsrs.vst3_process import IsolatedVst3Process, Vst3Error


class RenderError(Exception):
    pass


_MAX_FRAMES = 48_000 * 600
_MAX_SECONDS = 300


def render_wav(input_path, output_path, *, host, plugin, class_id, parameters=None, tail_seconds=0, max_seconds=_MAX_SECONDS):
    """Render into an exclusively created file; never replace an existing file."""
    input_path, output_path = Path(input_path), Path(output_path)
    if output_path.name in ('', '.', '..') or output_path.suffix.lower() != '.wav':
        raise RenderError('Výstup musí být nový soubor WAV.')
    if not isinstance(class_id, str) or not re.fullmatch(r'[0-9A-Fa-f]{32}', class_id):
        raise RenderError('Neplatný identifikátor třídy VST3.')
    if not isinstance(max_seconds, (int, float)) or not math.isfinite(max_seconds) or max_seconds <= 0:
        raise RenderError('Neplatný časový limit.')
    if type(tail_seconds) is not int or not 0 <= tail_seconds <= 10:
        raise RenderError('Dozvuk musí mít délku 0 až 10 sekund.')
    source_fd = parent_fd = None
    temporary = None
    output_created = False
    try:
        source_fd = os.open(input_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        before = os.fstat(source_fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > _MAX_FRAMES * 4 + 1024 * 1024:
            raise RenderError('Vstup není podporovaný běžný soubor WAV.')
        parent_fd = os.open(output_path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.stat(output_path.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise RenderError('Výstupní soubor již existuje; nebude přepsán.')
        temporary = '.newsrs-vst3-' + secrets.token_hex(16) + '.tmp'
        target_fd = os.open(temporary, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
        started = time.monotonic()
        input_hash, output_hash = hashlib.sha256(), hashlib.sha256()
        clipped = frames = 0
        with os.fdopen(source_fd, 'rb') as source, os.fdopen(target_fd, 'w+b') as target:
            source_fd = None
            with wave.open(source, 'rb') as reader, wave.open(target, 'wb') as writer:
                writer.setnchannels(2); writer.setsampwidth(2); writer.setframerate(48000)
                if (reader.getnchannels(), reader.getsampwidth(), reader.getframerate(), reader.getcomptype()) != (2, 2, 48000, 'NONE'):
                    raise RenderError('Podporováno je pouze stereo PCM16 WAV o frekvenci 48 kHz.')
                expected = reader.getnframes()
                if not 0 < expected <= _MAX_FRAMES or expected + tail_seconds * 48000 > _MAX_FRAMES:
                    raise RenderError('Délka vstupního zvuku přesahuje povolený rozsah.')
                with IsolatedVst3Process(host, plugin, class_id, **({'parameters': parameters} if parameters else {})) as effect:
                    latency = effect.latency_frames
                    skip = latency
                    written = 0

                    def write_processed(floats):
                        nonlocal skip, written, clipped
                        if time.monotonic() - started > max_seconds:
                            raise RenderError('Zpracování překročilo celkový časový limit.')
                        result = effect.process_block(floats)
                        count = len(result) // 8
                        discard = min(skip, count)
                        skip -= discard
                        result = result[discard * 8:]
                        values = struct.unpack('<' + 'f' * (len(result) // 4), result)
                        clipped += sum(1 for value in values if value < -1.0 or value > 32767 / 32768)
                        pcm = struct.pack('<' + 'h' * len(values), *(max(-32768, min(32767, round(v * 32768))) for v in values))
                        output_hash.update(pcm)
                        writer.writeframesraw(pcm)
                        written += len(values) // 2

                    while frames < expected:
                        if time.monotonic() - started > max_seconds:
                            raise RenderError('Zpracování překročilo celkový časový limit.')
                        raw = reader.readframes(min(512, expected - frames))
                        if not raw or len(raw) % 4:
                            raise RenderError('Vstupní WAV je neúplný.')
                        input_hash.update(raw)
                        samples = struct.unpack('<' + 'h' * (len(raw) // 2), raw)
                        floats = struct.pack('<' + 'f' * len(samples), *(s / 32768 for s in samples))
                        write_processed(floats)
                        frames += len(raw) // 4
                    # Drain both the reported latency and the selected trailing silence.
                    remaining = latency + tail_seconds * 48000
                    while remaining:
                        count = min(512, remaining)
                        write_processed(bytes(count * 8))
                        remaining -= count
                    if skip or written != expected + tail_seconds * 48000:
                        raise RenderError('Délku zpracovaného zvuku nelze ověřit.')
                if time.monotonic() - started > max_seconds:
                    raise RenderError('Zpracování překročilo celkový časový limit.')
                after = os.fstat(source.fileno())
                if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                    raise RenderError('Vstupní soubor se během zpracování změnil.')
            target.flush(); os.fsync(target.fileno())
        # Hard-linking from the same directory is atomic and fails if the name exists.
        os.link(temporary, output_path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd, follow_symlinks=False)
        output_created = True
        os.unlink(temporary, dir_fd=parent_fd); temporary = None
        os.fsync(parent_fd)
        return {'frames':written, 'sample_rate':48000, 'channels':2, 'clipped_samples':clipped,
                'effect_class_id':class_id.upper(), 'latency_compensated':True, 'latency_samples':latency, 'tail_included':bool(tail_seconds), 'tail_seconds':tail_seconds,
                'input_pcm_sha256':input_hash.hexdigest(), 'output_pcm_sha256':output_hash.hexdigest()}
    except (Vst3Error, wave.Error, EOFError, OSError, ValueError, struct.error) as error:
        if output_created:
            # A directory fsync error leaves publication uncertain: do not delete it.
            raise RenderError('Výstup mohl být vytvořen; před dalším pokusem ověřte cílový soubor.') from None
        if isinstance(error, Vst3Error):
            raise RenderError(str(error)) from None
        raise RenderError('Vstup, výstup nebo efekt nelze zpracovat.') from None
    finally:
        if source_fd is not None: os.close(source_fd)
        if temporary is not None and parent_fd is not None:
            try: os.unlink(temporary, dir_fd=parent_fd)
            except FileNotFoundError: pass
        if parent_fd is not None: os.close(parent_fd)


def main(argv=None):
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-native-code', action='store_true', help='Výslovně povolit izolované spuštění zvoleného VST3 efektu.')
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--plugin', type=Path, required=True)
    parser.add_argument('--class-id', required=True)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.allow_native_code:
        parser.error('Je nutné výslovně potvrdit --allow-native-code.')
    try:
        print(json.dumps(render_wav(args.input,args.output,host=args.host,plugin=args.plugin,class_id=args.class_id),ensure_ascii=False))
        return 0
    except RenderError as error:
        print(str(error),file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
