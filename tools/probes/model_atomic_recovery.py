"""Opt-in crash test of local VAE publication using only disposable copies."""
import argparse
import json
import os
from pathlib import Path
import select
import signal
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from newsrs.model_catalog import FILES
from newsrs.model_downloads import import_one
from threading import Event

SOURCE = Path.home() / '.local/share/localhost-recording-studio/models/yue2-3b/gguf'
SPEC = FILES[1]


def child(directory: Path, phase: str):
    if (directory.name != phase or directory.parent.parent != ROOT / 'data' / 'spikes'
            or not directory.parent.name.startswith('newsrs-model-atomic-')
            or directory.is_symlink() or directory.parent.is_symlink() or any(directory.iterdir())):
        raise RuntimeError('A new disposable test directory is required')
    import newsrs.model_downloads as module
    original_publish = module._publish_model
    original_fsync = os.fsync

    def pause():
        os.write(1, b'READY\n')
        os.kill(os.getpid(), signal.SIGSTOP)

    def publish(*args):
        if phase == 'before':
            pause()
        return original_publish(*args)

    def fsync(fd):
        if phase == 'after' and stat.S_ISDIR(os.fstat(fd).st_mode):
            pause()
        return original_fsync(fd)

    module._publish_model = publish
    module.os.fsync = fsync
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        import_one(fd, SOURCE, SPEC, Event(), lambda *_: None)
    finally:
        os.close(fd)


def run():
    base = ROOT / 'data' / 'spikes'
    source_before = (SOURCE / SPEC.name).stat()
    with tempfile.TemporaryDirectory(prefix='newsrs-model-atomic-', dir=base) as name:
        root = Path(name)
        results = {}
        for phase in ('before', 'after'):
            directory = root / phase
            directory.mkdir(mode=0o700)
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--child', phase, str(directory)],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            try:
                ready, _, _ = select.select([process.stdout], [], [], 180)
                if not ready or process.stdout.readline() != b'READY\n':
                    raise RuntimeError('Child did not reach the selected publication point')
                os.kill(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
                final = directory / SPEC.name
                partial = directory / (SPEC.name + '.part')
                if phase == 'before' and (not partial.is_file() or final.exists()):
                    raise RuntimeError('Unexpected state before publication')
                if phase == 'after' and (partial.exists() or not final.is_file() or final.stat().st_nlink != 1):
                    raise RuntimeError('Unexpected state after publication')
                fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    import_one(fd, SOURCE, SPEC, Event(), lambda *_: None)
                finally:
                    os.close(fd)
                if not final.is_file() or final.stat().st_size != SPEC.size or final.stat().st_nlink != 1 or partial.exists():
                    raise RuntimeError('Retry failed to recover model')
                results[phase] = {'child_killed': process.returncode == -signal.SIGKILL,
                                  'retry_verified': True, 'single_link': True}
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)
                process.stdout.close()
                process.stderr.close()
        source_after = (SOURCE / SPEC.name).stat()
        fields = ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
        if any(getattr(source_before, key) != getattr(source_after, key) for key in fields):
            raise RuntimeError('Source changed during the test')
        return {'ok': True, 'model': SPEC.name, 'bytes': SPEC.size, 'sha256': SPEC.sha256,
                'synthetic_crashes': results, 'source_metadata_unchanged': True,
                'power_loss_tested': False, 'disposable_data': True}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-real-vae', action='store_true')
    parser.add_argument('--child', choices=('before', 'after'), help=argparse.SUPPRESS)
    parser.add_argument('directory', nargs='?', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        if not args.directory or not args.directory.is_absolute() or not args.directory.is_dir():
            parser.error('A disposable directory is required')
        child(args.directory, args.child)
    elif args.run_real_vae:
        print(json.dumps(run(), indent=2))
    else:
        parser.error('Explicit --run-real-vae is required')


if __name__ == '__main__':
    main()
