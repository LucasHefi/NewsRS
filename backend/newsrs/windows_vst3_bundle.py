"""Bounded, read-only inventory of an explicitly selected Windows VST3 bundle.

This does not isolate code or prevent creation of additional directory entries.
Callers must recheck the inventory and must not treat it as trusted provenance.
"""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys

from newsrs.vst3_process import Vst3Error
from newsrs.windows_yue_inputs import ExpectedInput

MAX_ENTRIES = 4096
MAX_BYTES = 512 * 1024 * 1024
MAX_DEPTH = 32
STAGE_RESERVE_BYTES = 64 * 1024 * 1024


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_nlink)


@contextmanager
def inventory_bundle(host, bundle):
    """Hold verified files and directories while a bounded inventory is in use."""
    if sys.platform != 'win32': raise Vst3Error('Kontrola balíku vyžaduje Windows.')
    from newsrs.windows_files import hold_directory, hold_directory_tree, open_existing_regular_file
    host, bundle = Path(host), Path(bundle)
    if (not host.is_absolute() or not bundle.is_absolute() or '..' in host.parts or '..' in bundle.parts
            or bundle.suffix.lower() != '.vst3'):
        raise Vst3Error('Neplatná cesta k hostiteli nebo balíku.')
    with ExitStack() as stack:
        try:
            for parent in sorted({host.parent, bundle.parent}, key=str):
                stack.enter_context(hold_directory_tree(Path(parent.anchor), parent))
            file_records = []; directory_records = []; descriptors = []; total = [0]
            def file(path, relative):
                fd = open_existing_regular_file(path); stack.callback(os.close, fd)
                before = os.fstat(fd); total[0] += before.st_size
                if len(file_records)+len(directory_records) >= MAX_ENTRIES or total[0] > MAX_BYTES:
                    raise Vst3Error('Balík efektu překračuje povolenou velikost.')
                digest = hashlib.sha256()
                while block := os.read(fd, 1024*1024): digest.update(block)
                if _signature(os.fstat(fd)) != _signature(before): raise Vst3Error('Soubor efektu se změnil.')
                descriptors.append((fd, _signature(before)))
                record = {'path':relative, 'size':before.st_size, 'sha256':digest.hexdigest()}
                file_records.append(record)
                return record
            host_record = file(host, '@host')
            def directory(path, relative, depth):
                if depth > MAX_DEPTH or len(file_records)+len(directory_records) >= MAX_ENTRIES:
                    raise Vst3Error('Balík efektu překračuje povolený rozsah.')
                stack.enter_context(hold_directory(path))
                before = _signature(path.stat())
                entries = []
                for item in path.iterdir():
                    entries.append(item)
                    if len(entries)+len(file_records)+len(directory_records) >= MAX_ENTRIES:
                        raise Vst3Error('Balík efektu překračuje povolený rozsah.')
                entries.sort(key=lambda item: item.name.casefold())
                names = [item.name for item in entries]
                if len({name.casefold() for name in names}) != len(names): raise Vst3Error('Nejednoznačné názvy v balíku.')
                directory_records.append((path, before, tuple(names)))
                for item in entries:
                    info = item.lstat()
                    if getattr(info, 'st_file_attributes', 0) & 0x400:
                        raise Vst3Error('Balík obsahuje nepodporovaný odkaz.')
                    name = f'{relative}/{item.name}' if relative else item.name
                    if stat.S_ISDIR(info.st_mode): directory(item, name, depth+1)
                    elif stat.S_ISREG(info.st_mode): file(item, name)
                    else: raise Vst3Error('Balík obsahuje nepodporovaný soubor.')
            directory(bundle, '', 0)
            binary_name = f'Contents/x86_64-win/{bundle.stem}.vst3'
            binary = next((item for item in file_records if item['path'].casefold() == binary_name.casefold()), None)
            if not binary or not binary['size'] or not host_record['size']:
                raise Vst3Error('Chybí spustitelný hostitel nebo binární soubor efektu.')
            manifest = {'version':1, 'bundle':bundle.name, 'directories':[str(p.relative_to(bundle)).replace('\\','/')
                        for p, _, _ in directory_records], 'files':file_records}
            signature = hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False,
                                       separators=(',', ':')).encode('utf-8')).hexdigest()
            def verify_unchanged():
                for fd, expected in descriptors:
                    if _signature(os.fstat(fd)) != expected: raise Vst3Error('Soubor efektu se změnil.')
                for path, before, names in directory_records:
                    current_names = []
                    for item in path.iterdir():
                        current_names.append(item.name)
                        if len(current_names) > len(names): raise Vst3Error('Obsah balíku efektu se změnil.')
                    current = tuple(sorted(current_names, key=str.casefold))
                    if _signature(path.stat()) != before or current != names:
                        raise Vst3Error('Obsah balíku efektu se změnil.')
            def stage_to(destination):
                """Copy into a caller-owned, empty private directory; never clean it here."""
                from newsrs.windows_files import create_new_regular_file, create_private_directory, require_private_directory_acl
                destination = Path(destination)
                if (not destination.is_absolute() or '..' in destination.parts
                        or destination.is_relative_to(bundle) or bundle.is_relative_to(destination)):
                    raise Vst3Error('Neplatná cílová složka kopie.')
                verify_unchanged()
                with ExitStack() as target_stack:
                    target_stack.enter_context(hold_directory_tree(Path(destination.anchor), destination))
                    require_private_directory_acl(destination)
                    if next(destination.iterdir(), None) is not None:
                        raise Vst3Error('Cílová složka kopie není prázdná.')
                    try: free_bytes = shutil.disk_usage(destination).free
                    except (OSError, ValueError):
                        raise Vst3Error('Volné místo pro pracovní kopii nelze zjistit.') from None
                    if free_bytes < total[0] + STAGE_RESERVE_BYTES:
                        raise Vst3Error('Pro pracovní kopii efektu není dost volného místa.')
                    staged_bundle = destination / bundle.name
                    for index, (source_directory, _, _) in enumerate(directory_records):
                        relative = source_directory.relative_to(bundle)
                        target = staged_bundle if index == 0 else staged_bundle / relative
                        create_private_directory(target)
                        target_stack.enter_context(hold_directory(target))
                        require_private_directory_acl(target)
                    for index, ((source_fd, expected_info), record) in enumerate(zip(descriptors, file_records)):
                        target = destination/'vst3-host.exe' if index == 0 else staged_bundle/Path(record['path'])
                        os.lseek(source_fd, 0, os.SEEK_SET)
                        target_fd = create_new_regular_file(target)
                        digest = hashlib.sha256(); copied = 0
                        with os.fdopen(target_fd, 'wb') as output:
                            while block := os.read(source_fd, 1024*1024):
                                copied += len(block)
                                if copied > record['size']: raise Vst3Error('Soubor efektu se změnil.')
                                digest.update(block); output.write(block)
                            output.flush(); os.fsync(output.fileno())
                        if (copied != record['size'] or digest.hexdigest() != record['sha256']
                                or _signature(os.fstat(source_fd)) != expected_info):
                            raise Vst3Error('Kopii efektu nelze ověřit.')
                    verify_unchanged()
                    with inventory_bundle(destination/'vst3-host.exe', staged_bundle) as copied_inventory:
                        if copied_inventory['signature'] != signature:
                            raise Vst3Error('Kopie balíku neodpovídá soupisu.')
                    return {'host':destination/'vst3-host.exe', 'bundle':staged_bundle, 'signature':signature}
            verify_unchanged()
            yield {'signature':signature, 'manifest':deepcopy(manifest),
                   'host':ExpectedInput(host, host_record['size'], host_record['sha256']),
                   'plugin':ExpectedInput(bundle/Path(binary['path']), binary['size'], binary['sha256']),
                   'bundle':bundle, 'verify_unchanged':verify_unchanged, 'stage_to':stage_to}
        except (OSError, ValueError, TypeError, UnicodeError):
            raise Vst3Error('Balík efektu nelze bezpečně zkontrolovat.') from None
