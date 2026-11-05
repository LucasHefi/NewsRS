"""Opt-in host-side queue watcher; it never accepts network requests."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time


class StopFlag:
    """Signal handler changes only a boolean; polling remains interruptible."""
    def __init__(self): self.requested = False
    def set(self): self.requested = True
    def is_set(self): return self.requested
    def wait(self, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while not self.requested:
            remaining = deadline - time.monotonic()
            if remaining <= 0: break
            time.sleep(min(remaining, 0.25))
        return self.requested


class Reporter:
    def __init__(self, root: Path, token: str):
        self.root, self.token = root, token
        self.last = float('-inf')
        self.phase = None

    def __call__(self, phase: str) -> None:
        now = time.monotonic()
        if phase == self.phase and now - self.last < 2:
            return
        temporary = None
        try:
            fd, name = tempfile.mkstemp(prefix='.music-watch-status-', dir=self.root)
            temporary = Path(name)
            with os.fdopen(fd, 'w', encoding='ascii') as output:
                json.dump({'instance': self.token, 'monotonic': now, 'phase': phase}, output, separators=(',', ':'))
            os.replace(temporary, self.root / '.music-watch.status')
            self.last, self.phase = now, phase
        except OSError:
            # Monitoring must not stop the worker; the API will show unknown.
            pass
        finally:
            if temporary is not None:
                try: temporary.unlink(missing_ok=True)
                except OSError: pass


def wait_reported(stop: StopFlag, seconds: float, report, phase: str) -> bool:
    if report is None:
        return stop.wait(seconds)
    deadline = time.monotonic() + seconds
    while not stop.is_set():
        report(phase)
        remaining = deadline - time.monotonic()
        if remaining <= 0: break
        if stop.wait(min(2, remaining)): break
    return stop.is_set()


def pending(database: Path) -> bool:
    # Read-only mode prevents a typo from silently creating a new database.
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        now = datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')
        row = db.execute("SELECT 1 FROM generation_jobs WHERE (status='queued' AND ((engine IN ('yue2','yue2_len') AND model IN ('yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k')) OR (engine='acestep' AND model='acestep-v15-turbo'))) OR (status IN ('running','cancel_requested') AND lease_until <= ?) LIMIT 1", (now,)).fetchone()
        return row is not None


def stop_worker(worker: subprocess.Popen) -> None:
    if worker.poll() is not None:
        return
    try: worker.terminate()
    except ProcessLookupError: pass
    try: worker.wait(timeout=8)
    except subprocess.TimeoutExpired:
        try: worker.kill()
        except ProcessLookupError: pass
        worker.wait(timeout=8)


def watch(root: Path, stop: StopFlag, interval: int, report=None) -> None:
    database = root / 'newsrs.sqlite3'
    delay = interval
    was_error = False
    env = os.environ.copy()
    env['NEWSRS_DATA_DIR'] = str(root)
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])
    while not stop.is_set():
        if report: report('waiting')
        try:
            if not pending(database):
                delay = interval
                was_error = False
                wait_reported(stop, interval, report, 'waiting')
                continue
            worker = subprocess.Popen([sys.executable, '-m', 'newsrs.music_daemon', '--parent-pid', str(os.getpid())], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
            try:
                while worker.poll() is None:
                    if report: report('working')
                    if stop.wait(0.25): break
                if stop.is_set(): stop_worker(worker)
                code = worker.wait()
            finally:
                stop_worker(worker)
            if stop.is_set(): return
            if code == 0:
                delay = interval
                was_error = False
                continue
        except (OSError, sqlite3.Error):
            pass
        if not was_error:
            print('Hudební frontu se nepodařilo zpracovat; další kontrola bude odložena.', file=sys.stderr, flush=True)
            was_error = True
        wait_reported(stop, delay, report, 'error')
        delay = min(60, max(interval, delay * 2))


def main() -> int:
    parser = argparse.ArgumentParser(description='Výslovně spuštěný místní dohled nad hudební frontou.')
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--poll-seconds', type=int, default=5)
    parser.add_argument('--ready-fd', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--parent-pid', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    configured = os.environ.get('NEWSRS_DATA_DIR', '')
    if not args.run or not configured or not Path(configured).is_absolute() or not 1 <= args.poll_seconds <= 60:
        parser.error('Použijte --run a absolutní NEWSRS_DATA_DIR; interval musí být 1 až 60 sekund.')
    if args.ready_fd is not None and args.ready_fd < 3:
        parser.error('Neplatný souborový deskriptor.')
    if args.parent_pid is not None:
        from newsrs.parent_death import stop_when_parent_exits
        stop_when_parent_exits(args.parent_pid)
    root = Path(configured).resolve(strict=True)
    info = root.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or not (root / 'newsrs.sqlite3').is_file():
        print('Datová složka není připravena nebo není soukromá.', file=sys.stderr)
        return 2
    fd = os.open(root / '.music-watch.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        lock = os.fstat(fd)
        if not stat.S_ISREG(lock.st_mode) or lock.st_uid != os.getuid() or lock.st_mode & 0o077 or lock.st_nlink != 1:
            return 2
        for attempt in range(5):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if attempt == 4:
                    print('Sledování této hudební fronty již běží.', file=sys.stderr)
                    return 2
                # A read-side status check may briefly hold the same lock.
                time.sleep(0.05)
        token = secrets.token_hex(16)
        os.ftruncate(fd, 0)
        if os.write(fd, token.encode('ascii')) != len(token):
            raise OSError('Incomplete lock identity')
        stop = StopFlag()
        previous = {number: signal.signal(number, lambda _number, _frame: stop.set()) for number in (signal.SIGINT, signal.SIGTERM)}
        try:
            reporter = Reporter(root, token)
            gpu_stop = threading.Event()
            gpu_thread = None
            ace_server = None
            try:
                from newsrs.music_watch_gpu import run as report_gpu
                candidate = threading.Thread(target=report_gpu, args=(root, token, gpu_stop), daemon=True, name='newsrs-gpu-observer')
                candidate.start()
                gpu_thread = candidate
            except (ImportError, RuntimeError, OSError):
                # A missing or unavailable optional sensor must not disable the queue.
                pass
            try:
                from newsrs.music_watch_ace import Server
                candidate = Server(root, token); candidate.start(); ace_server = candidate
            except (ImportError, OSError, RuntimeError, ValueError):
                # Queue operation remains available when the optional verifier cannot start.
                pass
            try:
                if args.ready_fd is not None:
                    reporter('waiting')
                    try:
                        if os.write(args.ready_fd, b'1') != 1:
                            raise OSError('Incomplete readiness signal')
                    finally:
                        os.close(args.ready_fd)
                watch(root, stop, args.poll_seconds, reporter)
            finally:
                if ace_server is not None:
                    ace_server.close()
                gpu_stop.set()
                if gpu_thread is not None:
                    gpu_thread.join(timeout=3)
        finally:
            for number, handler in previous.items(): signal.signal(number, handler)
        return 0
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError):
        print('Sledování hudební fronty nelze spustit.', file=sys.stderr)
        sys.exit(2)
