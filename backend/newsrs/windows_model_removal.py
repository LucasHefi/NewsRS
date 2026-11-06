"""Remove only a confirmed managed variant under Windows directory guards."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path

from newsrs.model_catalog import MODEL_IDS, REVISION, files_for_model
from newsrs.model_lifecycle import file_identity
from newsrs.windows_files import (delete_open_file_on_close, hold_directory_tree,
                                  open_existing_regular_file, require_private_directory_acl)


@contextmanager
def guarded_directory(base):
    base = Path(base).absolute()
    directory = base / 'models' / 'yue2-gguf' / REVISION
    with hold_directory_tree(Path(base.anchor), directory):
        for path in (base, base / 'models', base / 'models' / 'yue2-gguf', directory):
            require_private_directory_acl(path)
        yield directory


def identity(base, name):
    try:
        with guarded_directory(base) as directory:
            fd = open_existing_regular_file(directory / name)
            try:
                return file_identity(name, os.fstat(fd))
            finally:
                os.close(fd)
    except OSError:
        return None


@contextmanager
def removal_guard(base):
    from newsrs.windows_bridge_lock import hold_model_preparation_lock, hold_music_worker_lock
    with guarded_directory(base) as directory:
        with hold_music_worker_lock(Path(base)):
            with hold_model_preparation_lock(directory):
                yield directory


def remove(directory, model_id, expected_identity):
    from newsrs.model_downloads import DownloadError
    item = MODEL_IDS[model_id]
    fd = open_existing_regular_file(directory / item.name, for_delete=True)
    try:
        info = os.fstat(fd)
        if file_identity(item.name, info) != expected_identity:
            raise DownloadError('Soubor se změnil. Obnovte stav modelů a potvrďte odstranění znovu.')
        delete_open_file_on_close(fd)
        return info.st_size
    finally:
        os.close(fd)


def discard_partials(base, model_id):
    """Delete only the selected variant's and shared VAE's partial files.

    Both existing files are opened and checked before either is marked for
    deletion. A later filesystem failure may still leave a partial result.
    """
    from newsrs.windows_bridge_lock import hold_model_preparation_lock
    from newsrs.model_downloads import DownloadError
    if model_id not in MODEL_IDS:
        raise DownloadError('Neznámá varianta modelu.')
    with guarded_directory(base) as directory:
        with hold_model_preparation_lock(directory):
            with ExitStack() as stack:
                files = []
                for item in files_for_model(model_id):
                    try:
                        fd = open_existing_regular_file(directory / (item.name + '.part'), for_delete=True)
                    except FileNotFoundError:
                        continue
                    stack.callback(os.close, fd)
                    files.append((fd, os.fstat(fd).st_size))
                for fd, _ in files:
                    delete_open_file_on_close(fd)
                return sum(size for _, size in files)
