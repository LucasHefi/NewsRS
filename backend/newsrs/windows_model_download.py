"""Internal resumable Windows downloader for explicitly pinned model files.

Callers must provide a private destination, trusted manifest and user consent.
This module is not connected to the public download manager yet.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import sys
from urllib.parse import urljoin

import httpx

from newsrs.model_catalog import REPOSITORY, REVISION, ModelFile
from newsrs.model_downloads import BUFFER, RESERVE, DownloadCancelled, DownloadError, _safe_url


def _verify(fd, item, cancel, report):
    before = os.fstat(fd)
    if before.st_size != item.size: raise DownloadError('Velikost souboru modelu nesouhlasí.')
    report(item.name, 'verifying', before.st_size)
    digest = hashlib.sha256(); os.lseek(fd, 0, os.SEEK_SET)
    while True:
        if cancel.is_set(): raise DownloadCancelled()
        block = os.read(fd, BUFFER)
        if not block: break
        digest.update(block)
    after = os.fstat(fd)
    signature = lambda x: (x.st_dev, x.st_ino, x.st_size, x.st_mtime_ns, x.st_ctime_ns, x.st_nlink)
    if signature(before) != signature(after) or digest.hexdigest() != item.sha256:
        raise DownloadError('Kontrolní součet souboru modelu nesouhlasí.')


def download_one(client, directory: Path, item: ModelFile, cancel, report):
    if sys.platform != 'win32': raise DownloadError('Windows stahování není dostupné.')
    if (not isinstance(item, ModelFile) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,199}\.gguf', item.name)
            or type(item.size) is not int or not 0 < item.size <= 16 * 1024**3
            or not isinstance(item.sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', item.sha256)):
        raise DownloadError('Neplatný popis souboru modelu.')
    directory = Path(directory)
    if not directory.is_absolute() or '..' in directory.parts: raise DownloadError('Neplatná složka modelů.')
    from newsrs.windows_files import (flush_directory, hold_directory_tree, open_existing_regular_file,
                                      open_or_create_private_partial, rename_open_file_no_replace, require_private_directory_acl)
    try:
        with hold_directory_tree(Path(directory.anchor), directory):
            require_private_directory_acl(directory)
            final, partial = directory/item.name, directory/(item.name + '.part')
            try: existing = open_existing_regular_file(final)
            except FileNotFoundError: existing = None
            if existing is not None:
                try: _verify(existing, item, cancel, report)
                finally: os.close(existing)
                return
            fd = open_or_create_private_partial(partial)
            try:
                offset = os.fstat(fd).st_size
                if offset > item.size: raise DownloadError('Rozpracovaný soubor je větší než očekávaný model.')
                if offset < item.size and shutil.disk_usage(directory).free < item.size - offset + RESERVE:
                    raise DownloadError('Pro stažení modelu není dost volného místa.')
                if offset < item.size:
                    url = f'https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{item.name}'
                    headers = {'Accept-Encoding':'identity'}
                    if offset: headers['Range'] = f'bytes={offset}-'
                    for _ in range(6):
                        if cancel.is_set(): raise DownloadCancelled()
                        if not _safe_url(url): raise DownloadError('Stahování bylo přesměrováno na nepovolenou adresu.')
                        with client.stream('GET', url, headers=headers) as response:
                            if response.status_code in (301, 302, 303, 307, 308):
                                location = response.headers.get('location')
                                if not location: raise DownloadError('Stahování nelze přesměrovat.')
                                url = urljoin(url, location); continue
                            if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                                raise DownloadError('Nečekané kódování stažených dat.')
                            if offset and response.status_code == 200:
                                os.ftruncate(fd, 0); offset = 0
                            elif offset and response.status_code == 206:
                                match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('content-range', ''))
                                if not match or tuple(map(int, match.groups())) != (offset, item.size - 1, item.size):
                                    raise DownloadError('Server vrátil neplatné pokračování stahování.')
                            elif offset or response.status_code != 200:
                                raise DownloadError('Vydavatel odmítl stažení modelu.')
                            os.lseek(fd, offset, os.SEEK_SET); total = offset
                            report(item.name, 'downloading', total)
                            for block in response.iter_bytes(chunk_size=BUFFER):
                                if cancel.is_set(): raise DownloadCancelled()
                                if total + len(block) > item.size: raise DownloadError('Stažený soubor je příliš velký.')
                                view = memoryview(block)
                                while view:
                                    count = os.write(fd, view)
                                    if count <= 0: raise DownloadError('Data modelu nelze uložit.')
                                    view = view[count:]
                                total += len(block); report(item.name, 'downloading', total)
                            os.fsync(fd)
                            if total != item.size: raise DownloadError('Stahování skončilo předčasně; lze je zopakovat.')
                            break
                    else: raise DownloadError('Příliš mnoho přesměrování při stahování.')
                _verify(fd, item, cancel, report)
                rename_open_file_no_replace(fd, final)
                flush_directory(directory)
            finally:
                os.close(fd)
    except (httpx.HTTPError, OSError) as error:
        code = getattr(error, 'winerror', None)
        detail = f' (Windows {code})' if type(code) is int and 0 <= code <= 65535 else ''
        raise DownloadError('Stahování nebo zápis selhaly' + detail + '; před opakováním zkontrolujte stav souborů.') from None


def prepare_model(client, directory: Path, model_id: str, cancel, report):
    """Prepare a pinned variant and its shared VAE under one process lock.

    This remains an internal building block; callers must establish consent and
    create the private directory before calling. Other operations need to take
    the same lock before they can safely participate.
    """
    from newsrs.model_catalog import MODEL_IDS, files_for_model
    if sys.platform != 'win32': raise DownloadError('Windows stahování není dostupné.')
    if model_id not in MODEL_IDS: raise DownloadError('Neznámá varianta modelu.')
    _prepare_files(client, directory, files_for_model(model_id), cancel, report)


def _prepare_files(client, directory: Path, files, cancel, report):
    from newsrs.windows_bridge_lock import hold_model_preparation_lock, ModelPreparationBusyError
    from newsrs.windows_files import hold_directory_tree, require_private_directory_acl
    directory = Path(directory)
    if not directory.is_absolute() or '..' in directory.parts: raise DownloadError('Neplatná složka modelů.')
    try:
        with hold_directory_tree(Path(directory.anchor), directory):
            require_private_directory_acl(directory)
            with hold_model_preparation_lock(directory):
                for item in files:
                    if cancel.is_set(): raise DownloadCancelled()
                    download_one(client, directory, item, cancel, report)
    except ModelPreparationBusyError:
        raise DownloadError('Příprava modelů již probíhá v jiné instanci aplikace.') from None
    except OSError:
        raise DownloadError('Úložiště modelů není bezpečně dostupné.') from None
