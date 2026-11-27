from hashlib import sha256
import os
from pathlib import Path
import selectors
import select
import json
import signal
import subprocess
import sys
import threading
import time
from uuid import uuid4
import wave

import pytest

from newsrs.yue_worker import (LIBRARIES, WorkerError, YueRequest, YueRuntime,
                               build_command, inspect_wav, start, verified_files, verify_unchanged)


def test_nar_progress_reads_only_complete_bounded_matching_lines_without_moving_offset(tmp_path):
    from newsrs.yue_worker import RunningYue
    path = tmp_path / 'worker.log'
    with path.open('w+b', buffering=0) as log:
        running = RunningYue(None, log)
        log.write(b'[AR] Step 20/32, nope\n[NAR] Step 2/31, 100 ms\n[NAR] Step 3/32, 100 ms\n[NAR] Step 4/32,')
        end = log.tell()
        assert running.nar_step(32) == 3 and log.tell() == end
        log.write(b' 100 ms\n[NAR] Step 99/32, 100 ms\n')
        assert running.nar_step(32) == 4
        log.write(b'x' * 20000 + b'\n[NAR] Step 11/32, 100 ms\n')
        assert running.nar_step(32) == 11
        assert running.nar_step(31) is None and running.nar_step(0) is None
    assert running.nar_step(32) is None


def test_ace_phase_accepts_only_complete_known_markers_without_moving_offset(tmp_path):
    from newsrs.yue_worker import RunningYue
    path = tmp_path / 'worker.log'
    with path.open('w+b', buffering=0) as log:
        running = RunningYue(None, log)
        log.write(b'[NEWSRS ACE] 51\n[NEWSRS ACE] 42\nnoise [NEWSRS ACE] 99\n[NEWSRS ACE] 52')
        end = log.tell()
        assert running.ace_phase() == 51 and log.tell() == end
        log.write(b'\n[NEWSRS ACE] 80\n[NEWSRS ACE] 99')
        assert running.ace_phase() == 80
        log.write(b'\n' + b'x' * 20000 + b'\n[NEWSRS ACE] 52\n')
        assert running.ace_phase() == 52
    assert running.ace_phase() is None


def runtime_fixture(tmp_path):
    engine = tmp_path / "engine"; engine.mkdir()
    hashes = {}
    for name in ("yue-synth", *LIBRARIES):
        file = engine / name; file.write_bytes(f"test:{name}".encode()); file.chmod(0o700)
        hashes[name] = sha256(file.read_bytes()).hexdigest()
    model = tmp_path / "model.gguf"; model.write_bytes(b"model")
    vae = tmp_path / "vae.gguf"; vae.write_bytes(b"vae")
    hashes["model"] = sha256(b"model").hexdigest(); hashes["vae"] = sha256(b"vae").hexdigest()
    return YueRuntime(engine, model, vae, hashes)


def test_pin_checks_and_sandbox_command_do_not_embed_lyrics(tmp_path):
    runtime = runtime_fixture(tmp_path)
    request = YueRequest("Soukromý text", "jemný pop", 10)
    with verified_files(runtime) as files:
        command = build_command(files, tmp_path, request)
        assert "--unshare-all" in command and "--die-with-parent" in command and "--clearenv" in command
        assert "--ro-bind-fd" in command
        assert "Soukromý text" not in repr(command) and "jemný pop" not in repr(command)
        assert "/work/request.json" in command and "/work/song.wav" in command
    runtime.model.write_bytes(b"changed")
    with pytest.raises(WorkerError):
        with verified_files(runtime):
            pass


def test_engine_symlink_cannot_escape_approved_directory(tmp_path):
    runtime = runtime_fixture(tmp_path)
    path = runtime.engine_dir / LIBRARIES[0]
    path.unlink(); path.symlink_to(runtime.model)
    with pytest.raises(WorkerError):
        with verified_files(runtime):
            pass


def test_checked_file_descriptor_survives_path_replacement(tmp_path):
    runtime = runtime_fixture(tmp_path)
    with verified_files(runtime) as files:
        original = runtime.model.read_bytes()
        replacement = tmp_path / "replacement"
        replacement.write_bytes(b"different model")
        replacement.replace(runtime.model)
        assert os.read(files.descriptors["model"], len(original)) == original


def test_in_place_model_change_is_detected_before_publication(tmp_path):
    runtime = runtime_fixture(tmp_path)
    with verified_files(runtime) as files:
        runtime.model.write_bytes(b"different content")
        with pytest.raises(WorkerError):
            verify_unchanged(files)


@pytest.mark.parametrize("kwargs", [{"duration_seconds": 4}, {"duration_seconds": 242}, {"steps": 0},
                                    {"seed": -1}, {"max_sequence": 100}, {"lyrics": "bad\x00text"}])
def test_request_validation(kwargs):
    values = {"lyrics": "Text", "style": "pop", "duration_seconds": 10, **kwargs}
    with pytest.raises(ValueError):
        YueRequest(**values)


@pytest.mark.skipif(sys.platform != 'linux' or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'), reason='Linux pidfd required')
def test_worker_runs_separately_and_can_be_stopped(tmp_path, monkeypatch):
    runtime = runtime_fixture(tmp_path)
    work = tmp_path / "staging"; work.mkdir()
    monkeypatch.setattr("newsrs.yue_worker.build_command", lambda files, directory, request:
                        [sys.executable, "-c", "import time; time.sleep(60)"])
    original_popen = subprocess.Popen
    def launch_without_bwrap_options(command, **kwargs):
        assert command[1] == '--info-fd'
        return original_popen([command[0], *command[3:]], **kwargs)
    monkeypatch.setattr('newsrs.yue_worker.subprocess.Popen', launch_without_bwrap_options)
    monkeypatch.setattr('newsrs.yue_worker._sandbox_reaper', lambda process, _fd: os.pidfd_open(process.pid))
    process = start(runtime, YueRequest("Text", "", 10), work)
    assert process.process.pid != os.getpid() and process.process.poll() is None
    assert (work / "request.json").stat().st_mode & 0o777 == 0o600
    process.stop()
    assert process.process.poll() is not None


@pytest.mark.skipif(sys.platform != 'linux' or not hasattr(os, 'pidfd_open'), reason='Linux pidfd required')
def test_stop_waits_for_sandbox_child_even_after_bwrap_leader_exited(tmp_path):
    from newsrs.yue_worker import RunningYue
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)
    class ExitedLeader:
        def poll(self): return 0
    log = (tmp_path / 'worker.log').open('w+b')
    running = RunningYue(ExitedLeader(), log, os.pidfd_open(child.pid))
    finished = threading.Event()
    errors = []
    def stop():
        try: running.stop()
        except Exception as error: errors.append(error)
        finally: finished.set()
    thread = threading.Thread(target=stop)
    thread.start()
    try:
        assert not finished.wait(.2), 'Stop returned while the sandbox child was still alive'
        child.terminate(); child.wait(timeout=5)
        assert finished.wait(5) and not errors
        assert running._reaper_fd is None and log.closed
    finally:
        if child.poll() is None: child.kill(); child.wait(timeout=5)
        thread.join(timeout=6)


@pytest.mark.skipif(sys.platform != 'linux' or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'), reason='Linux pidfd required')
def test_sandbox_metadata_pins_only_the_direct_child():
    from newsrs.yue_worker import _sandbox_reaper
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
    class Parent:
        pid = os.getpid()
        def poll(self): return None
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, json.dumps({'child-pid': child.pid}).encode())
        handle = _sandbox_reaper(Parent(), read_fd)
        try:
            assert not select.select([handle], [], [], 0)[0]
        finally:
            os.close(handle)
        class WrongParent:
            pid = os.getpid() + 100000
            def poll(self): return None
        os.write(write_fd, json.dumps({'child-pid': child.pid}).encode())
        with pytest.raises(WorkerError):
            _sandbox_reaper(WrongParent(), read_fd)
        assert child.poll() is None
    finally:
        os.close(read_fd); os.close(write_fd)
        if child.poll() is None: child.terminate(); child.wait(timeout=5)


def test_wav_validation_rejects_truncation_and_symlinks(tmp_path):
    good = tmp_path / "good.wav"
    with wave.open(str(good), "wb") as out:
        out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b"\x00\x00\x00\x00" * 100)
    assert inspect_wav(good)["frames"] == 100
    bad = tmp_path / "bad.wav"; bad.write_bytes(good.read_bytes()[:-4])
    with pytest.raises(WorkerError):
        inspect_wav(bad)
    link = tmp_path / "link.wav"; link.symlink_to(good)
    with pytest.raises(OSError):
        inspect_wav(link)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux bubblewrap test")
@pytest.mark.parametrize("with_lock", [False, True])
def test_sandbox_exits_if_its_supervisor_is_killed(tmp_path, with_lock):
    marker = "newsrs-parent-death-" + uuid4().hex
    bootstrap = r'''import fcntl, os, subprocess, sys, time
args = ['/usr/bin/bwrap','--unshare-all','--die-with-parent','--ro-bind','/usr','/usr',
        '--ro-bind','/lib','/lib','--ro-bind','/lib64','/lib64','--proc','/proc','--dev','/dev',
        '/usr/bin/bash','-c','exec -a "$1" /usr/bin/sleep 30','newsrs-test',sys.argv[1]]
passed_fds = ()
if sys.argv[3] == 'sync':
    fd = os.open(sys.argv[2], os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    args[1:1] = ['--sync-fd', str(fd)]
    passed_fds = (fd,)
p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, pass_fds=passed_fds)
time.sleep(0.5)
print(p.pid if p.poll() is None else 'unavailable', flush=True)
time.sleep(30)
'''
    parent = subprocess.Popen([sys.executable, "-c", bootstrap, marker, str(tmp_path / "lock"), "sync" if with_lock else "none"], stdout=subprocess.PIPE, text=True)
    worker_pid = None
    found = False
    def marked_process_exists():
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                if (entry / "cmdline").read_bytes().split(b"\0", 1)[0] == marker.encode():
                    return True
            except (FileNotFoundError, PermissionError, ProcessLookupError):
                pass
        return False
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(parent.stdout, selectors.EVENT_READ)
            if not selector.select(5):
                pytest.fail("Sandbox parent did not start")
            value = parent.stdout.readline().strip()
        if value == "unavailable":
            pytest.skip("V tomto prostředí nelze vytvořit izolovaný namespace.")
        worker_pid = int(value)
        ready_deadline = time.monotonic() + 5
        while time.monotonic() < ready_deadline and not marked_process_exists():
            time.sleep(0.1)
        assert marked_process_exists(), "Sandbox child did not start"
        parent.kill(); parent.wait(timeout=5)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            found = marked_process_exists()
            if not found:
                break
            time.sleep(0.1)
        assert not found, "Sandbox or child remained alive after supervisor death"
    finally:
        if parent.poll() is None:
            parent.kill(); parent.wait(timeout=5)
        if worker_pid is not None and found:
            try:
                os.killpg(worker_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.skipif(sys.platform != 'linux' or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'), reason='Linux pidfd required')
def test_worker_passes_lock_descriptor_to_bwrap_monitor(tmp_path, monkeypatch):
    import fcntl
    from newsrs.yue_worker import start_verified
    runtime = runtime_fixture(tmp_path)
    work = tmp_path / 'work'; work.mkdir()
    lock_fd = os.open(tmp_path / 'worker.lock', os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(lock_fd, fcntl.LOCK_EX)
    captured = {}
    class DummyProcess:
        pid = 123
    def fake_popen(command, **kwargs):
        captured.update(command=command, kwargs=kwargs)
        return DummyProcess()
    monkeypatch.setattr('newsrs.yue_worker.subprocess.Popen', fake_popen)
    monkeypatch.setattr('newsrs.yue_worker._sandbox_reaper', lambda _process, _fd: os.open('/dev/null', os.O_RDONLY))
    try:
        with verified_files(runtime) as files:
            handle = start_verified(files, YueRequest('Text', '', 10), work, worker_lock_fd=lock_fd)
            assert captured['command'][0] == '/usr/bin/bwrap'
            assert captured['command'][1:3] == ['--sync-fd', str(lock_fd)]
            assert lock_fd in captured['kwargs']['pass_fds']
            assert set(files.descriptors.values()).issubset(captured['kwargs']['pass_fds'])
            assert '--info-fd' in captured['command']
            handle._close_reaper()
            handle._log.close()
    finally:
        os.close(lock_fd)


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux flock and bubblewrap required')
def test_sandbox_sync_fd_keeps_worker_lock_after_supervisor_death(tmp_path):
    """A deliberate no-parent-death control leaves only our synthetic child alive."""
    import fcntl
    bootstrap = r'''import fcntl, os, subprocess, sys
fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX)
args = ['/usr/bin/bwrap', '--unshare-all', '--ro-bind', '/usr', '/usr', '--ro-bind', '/lib', '/lib',
        '--ro-bind', '/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev']
if sys.argv[2] == 'sync': args += ['--sync-fd', str(fd)]
args += ['/usr/bin/python3', '-u', '-c', 'import time; print("READY", flush=True); time.sleep(30)']
p = subprocess.Popen(args, pass_fds=(fd,) if sys.argv[2] == 'sync' else (), start_new_session=True,
                     stderr=subprocess.DEVNULL)
print('PID=' + str(p.pid), flush=True)
p.wait()
'''
    def acquire(fd):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
    for mode, expected_held in [('no-sync', False), ('sync', True)]:
        lock_path = tmp_path / f'{mode}.lock'
        parent = subprocess.Popen([sys.executable, '-u', '-c', bootstrap, str(lock_path), mode],
                                  stdout=subprocess.PIPE, bufsize=0)
        sandbox_pid = None
        lock_fd = None
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(parent.stdout, selectors.EVENT_READ)
                if not selector.select(8): pytest.fail('Synthetic sandbox did not start')
                pid_line = parent.stdout.readline().strip()
                assert pid_line.startswith(b'PID=')
                sandbox_pid = int(pid_line[4:])
                if not selector.select(8):
                    if parent.poll() is not None: pytest.skip('Bubblewrap namespace is unavailable')
                    pytest.fail('Synthetic sandbox did not become ready')
                assert parent.stdout.readline().strip() == b'READY'
            lock_fd = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW)
            assert not acquire(lock_fd)
            parent.kill(); parent.wait(timeout=5)
            # This sandbox intentionally has no --die-with-parent: it stays
            # alive so the lock's ownership is observable after parent death.
            assert acquire(lock_fd) is not expected_held
            if not expected_held: fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            if parent.poll() is None: parent.kill(); parent.wait(timeout=5)
            if sandbox_pid is not None:
                try: os.killpg(sandbox_pid, signal.SIGKILL)
                except ProcessLookupError: pass
            if lock_fd is not None:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and not acquire(lock_fd): time.sleep(.05)
                assert acquire(lock_fd), 'Synthetic sandbox retained the lock after termination'
                os.close(lock_fd)


def test_real_gpu_probes_require_explicit_flag(tmp_path):
    root = Path(__file__).resolve().parents[2] / 'tools' / 'probes'
    for name in ('yue2_lock_real_smoke.py', 'yue2_lock_crash_smoke.py'):
        for args in ([], ['--invalid']):
            result = subprocess.run([sys.executable, str(root / name), *args], cwd=tmp_path,
                                    capture_output=True, text=True, timeout=5)
            assert result.returncode == 2 and '--run-synthetic-gpu' in result.stderr
            assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform != 'linux' or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'), reason='Linux pidfd required')
def test_started_but_unidentified_sandbox_is_reported_unconfirmed(tmp_path, monkeypatch):
    from newsrs.yue_worker import SandboxExitUnconfirmed
    runtime = runtime_fixture(tmp_path)
    work = tmp_path / 'work'; work.mkdir()
    class FakeProcess:
        pid = 12345
        def poll(self): return None
        def wait(self, timeout): return -9
    signals = []
    monkeypatch.setattr('newsrs.yue_worker.subprocess.Popen', lambda *_a, **_kw: FakeProcess())
    monkeypatch.setattr('newsrs.yue_worker.os.killpg', lambda pid, sig: signals.append((pid, sig)))
    monkeypatch.setattr('newsrs.yue_worker._sandbox_reaper', lambda *_a: (_ for _ in ()).throw(WorkerError('bad metadata')))
    with pytest.raises(SandboxExitUnconfirmed):
        start(runtime, YueRequest('Text', '', 10), work)
    assert signals == [(12345, signal.SIGKILL)]


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux worker required')
def test_worker_without_pidfd_support_fails_before_starting_process(tmp_path, monkeypatch):
    runtime = runtime_fixture(tmp_path)
    work = tmp_path / 'work'; work.mkdir()
    monkeypatch.delattr('newsrs.yue_worker.signal.pidfd_send_signal', raising=False)
    monkeypatch.setattr('newsrs.yue_worker.subprocess.Popen', lambda *_a, **_kw: pytest.fail('unexpected process'))
    with pytest.raises(WorkerError, match='sledování'):
        start(runtime, YueRequest('Text', '', 10), work)
    assert not list(work.iterdir())
