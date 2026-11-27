"""Remove only the registered audio file in the private artifact directory."""
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import sys
from uuid import UUID

from newsrs.music_encoding import AudioFormat, audio_name


def _require_absent(read_info):
    try:
        read_info()
    except FileNotFoundError:
        return
    raise OSError('Artifact path appeared before deletion')


@contextmanager
def prepare_audio_deletion(root: Path, identifier: str, encoding: AudioFormat = "wav"):
    if str(UUID(identifier)) != identifier:
        raise ValueError('Invalid artifact identifier')
    folder = root / 'music-artifacts'
    name = audio_name(identifier, encoding)
    if sys.platform == 'win32':
        from newsrs.windows_files import delete_open_file_on_close, flush_directory, hold_directory_tree, open_existing_regular_file, require_private_directory_acl
        folder = folder.absolute()
        try:
            folder.lstat()
        except FileNotFoundError:
            yield lambda: _require_absent(folder.lstat)
            return
        with hold_directory_tree(Path(folder.anchor), folder):
            require_private_directory_acl(folder)
            try:
                fd = open_existing_regular_file(folder / name, for_delete=True)
            except FileNotFoundError:
                def verify_absent():
                    _require_absent((folder / name).lstat)
                    flush_directory(folder)
                yield verify_absent
                return
            try:
                def remove():
                    nonlocal fd
                    delete_open_file_on_close(fd)
                    os.close(fd)
                    fd = None
                    flush_directory(folder)
                yield remove
            finally:
                if fd is not None:
                    os.close(fd)
        return

    try:
        directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        yield lambda: _require_absent(folder.lstat)
        return
    try:
        info = os.fstat(directory)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError('Artifact directory is not private')
        try:
            original = os.stat(name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            def verify_absent():
                _require_absent(lambda: os.stat(name, dir_fd=directory, follow_symlinks=False))
                os.fsync(directory)
            yield verify_absent
            return
        if not stat.S_ISREG(original.st_mode) or original.st_uid != os.getuid() or original.st_nlink != 1:
            raise OSError('Artifact is not an owned single-link file')

        def remove():
            try:
                current = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                os.fsync(directory)
                return
            if (not stat.S_ISREG(current.st_mode) or current.st_uid != original.st_uid or current.st_nlink != 1
                    or (current.st_dev, current.st_ino, current.st_ctime_ns) != (original.st_dev, original.st_ino, original.st_ctime_ns)):
                raise OSError('Artifact changed before deletion')
            os.unlink(name, dir_fd=directory)
            os.fsync(directory)

        yield remove
    finally:
        os.close(directory)
