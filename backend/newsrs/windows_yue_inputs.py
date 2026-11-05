"""Pin and verify explicitly specified files for a future Windows YuE2 worker.

This is not a runtime detector, installer or sandbox. The caller must obtain
trusted expected sizes and digests and keep the context open through use.
"""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import sys


class InputError(Exception):
    pass


@dataclass(frozen=True)
class ExpectedInput:
    path: Path
    size: int
    sha256: str


@contextmanager
def verified_inputs(expected: dict[str, ExpectedInput], *, required_names=frozenset({'engine', 'model', 'vae'})):
    """Hold validated files and ancestor directories until the caller exits.

    Ordinary single-link files must match the supplied exact size and digest.
    Open handles deny other processes write and delete sharing. This does not
    prove provenance, restrict loaded DLLs, protect against privileged actors,
    or isolate a native engine. No executable is started here.
    """
    if sys.platform != 'win32':
        raise InputError('Ověření souborů je dostupné pouze ve Windows.')
    if (required_names not in (frozenset({'engine', 'model', 'vae'}), frozenset({'engine', 'model'}))
            or not isinstance(expected, dict) or not required_names <= set(expected)
            or not len(required_names) <= len(expected) <= 35):
        raise InputError('Chybí seznam souborů enginu a modelu.')
    from newsrs.windows_files import hold_directory_tree, open_existing_regular_file
    normalized = {}
    seen = set()
    for name, item in expected.items():
        if (not isinstance(name, str) or not re.fullmatch(r'(engine|model|vae|library_[0-9]{1,2})', name)
                or not isinstance(item, ExpectedInput) or not isinstance(item.path, (str, Path)) or type(item.size) is not int
                or not 0 < item.size <= 16 * 1024 ** 3 or not isinstance(item.sha256, str)
                or not re.fullmatch(r'[0-9a-f]{64}', item.sha256)):
            raise InputError('Neplatný popis souboru enginu nebo modelu.')
        path = Path(item.path)
        if not path.is_absolute() or '..' in path.parts or not path.name:
            raise InputError('Neplatná cesta k souboru enginu nebo modelu.')
        key = os.path.normcase(str(path))
        if key in seen:
            raise InputError('Soubory enginu a modelu se nesmí překrývat.')
        seen.add(key); normalized[name] = (path, item)
    with ExitStack() as stack:
        try:
            for parent in sorted({path.parent for path, _ in normalized.values()}, key=str):
                stack.enter_context(hold_directory_tree(Path(parent.anchor), parent))
            descriptors = {}
            for name, (path, item) in normalized.items():
                fd = open_existing_regular_file(path)
                stack.callback(os.close, fd)
                before = os.fstat(fd)
                if before.st_size != item.size:
                    raise InputError('Velikost souboru enginu nebo modelu nesouhlasí.')
                digest = hashlib.sha256()
                while block := os.read(fd, 1024 * 1024):
                    digest.update(block)
                after = os.fstat(fd)
                signature = lambda value: (value.st_dev, value.st_ino, value.st_size,
                                           value.st_mtime_ns, value.st_ctime_ns, value.st_nlink)
                if signature(before) != signature(after) or digest.hexdigest() != item.sha256:
                    raise InputError('Kontrolní součet souboru enginu nebo modelu nesouhlasí.')
                os.lseek(fd, 0, os.SEEK_SET)
                descriptors[name] = fd
        except (OSError, ValueError, TypeError):
            raise InputError('Soubory enginu nebo modelu nelze bezpečně ověřit.') from None
        yield {name: path for name, (path, _) in normalized.items()}, descriptors
