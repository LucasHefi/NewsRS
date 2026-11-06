"""Internal bounded class scan for explicitly trusted Windows VST3 binaries.

The process job owns cooperative descendants but is not a security sandbox.
This module does not establish plugin provenance or verify complete bundles.
"""
from contextlib import ExitStack
import os
import math
from pathlib import Path
import queue
import re
import struct
import subprocess
import sys
import threading

from newsrs.vst3_process import Vst3Error

_MAGIC = b'NRSV3L\x01\x00'
_LIMIT = 2 * 1024 * 1024
_unconfirmed_inputs = []
_LAUNCH = """import subprocess,sys
if sys.stdin.buffer.readline(6) != b'start\\n': raise SystemExit(2)
raise SystemExit(subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True))
"""


def parse_classes(data):
    if not isinstance(data, bytes) or len(data) > _LIMIT:
        raise Vst3Error('Neplatný seznam tříd efektu.')
    position = 0
    def take(size):
        nonlocal position
        if size < 0 or position + size > len(data): raise Vst3Error('Neúplný seznam tříd efektu.')
        result = data[position:position+size]; position += size
        return result
    try:
        if take(8) != _MAGIC: raise Vst3Error('Neplatný seznam tříd efektu.')
        count, = struct.unpack('<I', take(4))
        if count > 512: raise Vst3Error('Příliš mnoho tříd efektu.')
        found = []; identifiers = set()
        for _ in range(count):
            identifier = take(32).decode('ascii').upper()
            if not re.fullmatch(r'[0-9A-F]{32}', identifier) or identifier in identifiers:
                raise Vst3Error('Neplatná identita třídy efektu.')
            identifiers.add(identifier); fields = []
            for _ in range(3):
                size, = struct.unpack('<I', take(4))
                if size > 1024: raise Vst3Error('Příliš dlouhý údaj efektu.')
                value = take(size).decode('utf-8')
                if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                    raise Vst3Error('Neplatný údaj efektu.')
                fields.append(value)
            if not fields[0]: raise Vst3Error('Efekt nemá název.')
            found.append(dict(zip(('class_id','name','vendor','version'), (identifier,*fields))))
        if position != len(data): raise Vst3Error('Nadbytečná data seznamu efektů.')
        return found
    except (UnicodeError, struct.error):
        raise Vst3Error('Neplatný seznam tříd efektu.') from None


def parse_parameters(data):
    if not isinstance(data, bytes) or len(data) > _LIMIT:
        raise Vst3Error('Neplatný seznam parametrů efektu.')
    position = 0
    def take(size):
        nonlocal position
        if size < 0 or position + size > len(data): raise Vst3Error('Neúplný seznam parametrů efektu.')
        value = data[position:position+size]; position += size
        return value
    try:
        if take(8) != b'NRSV3P\x01\x00': raise Vst3Error('Neplatný seznam parametrů efektu.')
        count, = struct.unpack('<I', take(4))
        if count > 1024: raise Vst3Error('Příliš mnoho parametrů efektu.')
        found = []; identifiers = set()
        for _ in range(count):
            identifier, steps, flags, default, current = struct.unpack('<Iiidd', take(28))
            if (identifier in identifiers or not 0 <= steps <= 1_000_000 or flags < 0
                    or not math.isfinite(default) or not 0 <= default <= 1
                    or not math.isfinite(current) or not 0 <= current <= 1):
                raise Vst3Error('Neplatný parametr efektu.')
            identifiers.add(identifier); fields = []
            for _ in range(2):
                size, = struct.unpack('<I', take(4))
                if size > 1024: raise Vst3Error('Příliš dlouhý údaj efektu.')
                value = take(size).decode('utf-8')
                if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                    raise Vst3Error('Neplatný údaj efektu.')
                fields.append(value)
            if not fields[0]: raise Vst3Error('Parametr nemá název.')
            found.append({'id':identifier, 'steps':steps, 'flags':flags, 'default':default, 'current':current,
                          'title':fields[0], 'unit':fields[1],
                          'editable':bool(flags & 1) and not bool(flags & (2 | 16 | 32768))})
        if position != len(data): raise Vst3Error('Nadbytečná data seznamu parametrů.')
        return found
    except (UnicodeError, struct.error):
        raise Vst3Error('Neplatný seznam parametrů efektu.') from None


def scan_classes(host, plugin, *, plugin_bundle=None, timeout=20):
    return parse_classes(_scan(host, plugin, '--list', plugin_bundle=plugin_bundle, timeout=timeout))


def scan_parameters(host, plugin, class_id, *, plugin_bundle=None, timeout=20):
    if not isinstance(class_id, str) or not re.fullmatch(r'[0-9A-Fa-f]{32}', class_id):
        raise Vst3Error('Neplatná identita třídy efektu.')
    return parse_parameters(_scan(host, plugin, '--parameters='+class_id.upper(), plugin_bundle=plugin_bundle, timeout=timeout))


def _scan(host, plugin, operation, *, plugin_bundle=None, timeout=20):
    """Run one fixed scan against pinned files in a bounded cooperative process."""
    if sys.platform != 'win32' or type(timeout) is not int or not 1 <= timeout <= 120:
        raise Vst3Error('Tato kontrola vyžaduje Windows a platný časový limit.')
    from newsrs.windows_yue_inputs import verified_inputs
    from newsrs.windows_process_job import WindowsProcessJob
    with ExitStack() as stack:
        paths, _ = stack.enter_context(verified_inputs({'engine':host, 'model':plugin},
            required_names=frozenset({'engine','model'})))
        argument = paths['model']
        if plugin_bundle is not None:
            bundle = Path(plugin_bundle)
            expected = bundle/'Contents'/'x86_64-win'/(bundle.stem+'.vst3')
            if (not bundle.is_absolute() or '..' in bundle.parts or bundle.suffix.lower() != '.vst3'
                    or os.path.normcase(str(expected)) != os.path.normcase(str(argument))):
                raise Vst3Error('Neplatná cesta k VST3 balíku.')
            argument = bundle
        job = stack.enter_context(WindowsProcessJob())
        child = job.start_cooperative([sys.executable, '-I', '-c', _LAUNCH, str(paths['engine']), str(argument), operation],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
        result = queue.Queue(maxsize=1)
        def read():
            try:
                data = bytearray()
                while block := os.read(child.stdout.fileno(), 65536):
                    data.extend(block)
                    if len(data) > _LIMIT: raise ValueError('Output limit exceeded')
                result.put(bytes(data))
            except (OSError, ValueError): result.put(None)
        reader = threading.Thread(target=read, daemon=True); reader.start()
        try:
            code = child.wait(timeout=timeout)
            try: data = result.get(timeout=2)
            except queue.Empty: raise Vst3Error('Načítání seznamu efektů se neukončilo.') from None
            if code != 0 or data is None: raise Vst3Error('Načtení seznamu efektů selhalo.')
            return data
        except subprocess.TimeoutExpired:
            raise Vst3Error('Načtení seznamu efektů překročilo časový limit.') from None
        finally:
            try:
                job.close()
                if child.poll() is None:
                    try: child.wait(timeout=5)
                    except subprocess.TimeoutExpired: pass
                reader.join(timeout=2)
                if child.stdin: child.stdin.close()
                if child.stdout and not reader.is_alive(): child.stdout.close()
            except (OSError, ValueError, subprocess.SubprocessError):
                _unconfirmed_inputs.append(stack.pop_all())
                raise Vst3Error('Ukončení kontroly efektu nelze potvrdit.') from None
            if child.poll() is None or reader.is_alive():
                _unconfirmed_inputs.append(stack.pop_all())
                raise Vst3Error('Ukončení kontroly efektu nelze potvrdit.')
