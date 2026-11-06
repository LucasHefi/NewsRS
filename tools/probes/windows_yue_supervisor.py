"""Exercise the internal Windows queue coordinator with a synthetic engine."""
from contextlib import closing
import hashlib
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    if len(sys.argv) == 6 and sys.argv[1] == '--owner':
        data, binary, model, vae = (Path(value).resolve(strict=True) for value in sys.argv[2:])
        if (not data.is_relative_to(runner) or not data.parent.name.startswith('newsrs-windows-supervisor-')
                or binary != runner/'yue-fixture'/'Release'/'newsrs_yue_worker.exe'
                or model != data.parent/'model.gguf' or vae != data.parent/'vae.gguf'):
            raise SystemExit('Unexpected disposable inputs.')
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        from newsrs.db import create_sqlite_engine
        from newsrs.job_queue import JobQueue
        from newsrs.windows_yue_inputs import ExpectedInput
        from newsrs.windows_yue_supervisor import run_one
        def expected(path):
            value = path.read_bytes()
            return ExpectedInput(path, len(value), hashlib.sha256(value).hexdigest())
        engine = create_sqlite_engine(data/'newsrs.sqlite3')
        try:
            run_one(JobQueue(engine), {'engine':expected(binary), 'model':expected(model), 'vae':expected(vae)},
                    data, model='model', timeout_seconds=120)
        finally: engine.dispose()
        return
    if len(sys.argv) != 2: raise SystemExit('Expected the synthetic fixture.')
    fixture_binary = Path(sys.argv[1]).resolve(strict=True)
    if fixture_binary != runner / 'yue-fixture' / 'Release' / 'newsrs_yue_worker.exe':
        raise SystemExit('Expected the freshly built synthetic fixture.')
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobQueue, JobSpec
    from newsrs.migrate import upgrade_database
    from newsrs.windows_files import create_private_directory, hold_directory
    from newsrs.windows_yue_inputs import ExpectedInput
    from newsrs.windows_bridge_lock import MusicWorkerBusyError, hold_music_worker_lock
    from newsrs.windows_yue_supervisor import _remove_completed_request, run_one
    from newsrs.windows_yue_process import _LAUNCHER, _inheritable_copy
    from synthetic_restore_fixture import populate
    with tempfile.TemporaryDirectory(prefix='newsrs-windows-supervisor-', dir=runner) as temporary:
        parent = Path(temporary); data = parent/'data'
        with hold_directory(parent): create_private_directory(data)
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        upgrade_database(data/'newsrs.sqlite3')
        fixture = populate(data)
        engine = create_sqlite_engine(data/'newsrs.sqlite3')
        try:
            queue = JobQueue(engine)
            original = queue.get(fixture['queued_id'])
            with closing(sqlite3.connect(data/'newsrs.sqlite3')) as database:
                token, = database.execute('SELECT lease_token FROM generation_jobs WHERE id=?', (fixture['running_id'],)).fetchone()
            queue.cancel(fixture['running_id']); queue.acknowledge_cancel(fixture['running_id'], token)
            queue.cancel(fixture['queued_id'])
            model = parent/'model.gguf'; model.write_bytes(b'synthetic model')
            vae = parent/'vae.gguf'; vae.write_bytes(b'synthetic vae')
            def descriptor(path):
                value = path.read_bytes()
                return ExpectedInput(path, len(value), hashlib.sha256(value).hexdigest())
            expected = {'engine':descriptor(fixture_binary), 'model':descriptor(model), 'vae':descriptor(vae)}
            def enqueue(style, steps=8):
                spec = JobSpec(original.lyric_revision_id, 'yue2', 'model', 10, 42, style=style, steps=steps)
                return queue.enqueue('windows-supervisor-'+style, spec)[0]
            success = enqueue('fixture-success')
            result = run_one(queue, expected, data, model='model', timeout_seconds=30)
            if result.status != 'succeeded' or result.job_id != success.id or queue.get(success.id).status != 'succeeded':
                raise RuntimeError('Synthetic job did not succeed')
            success_dir = Path(result.staging)
            if not result.request_removed or (success_dir/'request.json').exists() or not (success_dir/'song.wav').is_file():
                raise RuntimeError('Successful job did not remove only its request')
            request_path = success_dir/'request.json'; request_path.write_bytes(b'synthetic')
            other_link = success_dir/'extra-link'; os.link(request_path, other_link)
            if _remove_completed_request(data, success_dir) or request_path.read_bytes() != b'synthetic' or other_link.read_bytes() != b'synthetic':
                raise RuntimeError('Unexpectedly removed hard-linked request')
            other_link.unlink(); request_path.unlink()
            from fastapi.testclient import TestClient
            from newsrs.main import app
            with TestClient(app) as client:
                response = client.get(f'/api/v1/tracks/{success.id}/audio')
                if response.status_code != 200 or response.content[:4] != b'RIFF':
                    raise RuntimeError('Synthetic result is not available through the API')
            for style, code in [('fixture-fail', 'worker_error'), ('fixture-invalid', 'invalid_output')]:
                job = enqueue(style)
                result = run_one(queue, expected, data, model='model', timeout_seconds=30)
                state = queue.get(job.id)
                if result.status != 'failed' or state.failure_code != code or (data/'music-artifacts'/f'{job.id}.wav').exists():
                    raise RuntimeError('Synthetic failure was not handled: '+style)
            hanging = enqueue('fixture-hang-fixture-progress', steps=4)
            result_holder = []; errors = []
            def worker():
                try: result_holder.append(run_one(queue, expected, data, model='model', timeout_seconds=30))
                except Exception as error: errors.append(type(error).__name__)
            thread = threading.Thread(target=worker, daemon=True); thread.start()
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and thread.is_alive():
                markers = list((data/'music-staging').glob(f'{hanging.id}-*/song.wav'))
                try:
                    if markers and markers[0].read_bytes().startswith(b'running '): break
                except OSError: pass
                time.sleep(.1)
            else: raise RuntimeError('Synthetic hanging engine did not start')
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and thread.is_alive():
                if queue.get(hanging.id).progress == .5: break
                time.sleep(.1)
            else: raise RuntimeError('Synthetic engine progress was not recorded')
            contender = enqueue('fixture-success-contender')
            try: run_one(queue, expected, data, model='model', timeout_seconds=10)
            except MusicWorkerBusyError: pass
            else: raise RuntimeError('Concurrent worker was not rejected')
            if queue.get(contender.id).status != 'queued':
                raise RuntimeError('Rejected worker changed the queued job')
            code = ("from pathlib import Path\nimport sys\n"
                    "from newsrs.windows_bridge_lock import hold_music_worker_lock, MusicWorkerBusyError\n"
                    "try:\n with hold_music_worker_lock(Path(sys.argv[1])): pass\n"
                    "except MusicWorkerBusyError: raise SystemExit(23)\n")
            other = subprocess.run([sys.executable, '-c', code, str(data)], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
            if other.returncode != 23: raise RuntimeError('Independent worker was not excluded')
            queue.cancel(contender.id)
            queue.cancel(hanging.id)
            thread.join(timeout=20)
            if (thread.is_alive() or errors or len(result_holder) != 1 or result_holder[0].status != 'cancelled'
                    or queue.get(hanging.id).status != 'cancelled'
                    or (data/'music-artifacts'/f'{hanging.id}.wav').exists()):
                raise RuntimeError('Cancellation did not stop and cancel the job')
            with hold_music_worker_lock(data): pass
            timeout_job = enqueue('fixture-hang-timeout')
            timeout = run_one(queue, expected, data, model='model', timeout_seconds=2)
            if timeout.status != 'failed' or queue.get(timeout_job.id).failure_code != 'worker_error':
                raise RuntimeError('Timeout did not fail the synthetic job')
            kernel = ctypes.WinDLL('kernel32.dll', use_last_error=True, winmode=0x00000800)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel.WaitForSingleObject.restype = wintypes.DWORD
            kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel.TerminateProcess.restype = wintypes.BOOL
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]; kernel.CloseHandle.restype = wintypes.BOOL
            marker = parent / 'inherited-engine-pid'; launcher = None; engine_handle = None
            child_code = "from pathlib import Path\nimport os,sys,time\nPath(sys.argv[1]).write_text(str(os.getpid()))\ntime.sleep(120)"
            try:
                with hold_music_worker_lock(data) as owner_lock:
                    with _inheritable_copy(owner_lock) as inherited:
                        startup = subprocess.STARTUPINFO()
                        startup.lpAttributeList = {'handle_list':[inherited]}
                        launcher = subprocess.Popen([sys._base_executable, '-I', '-c', _LAUNCHER, str(inherited),
                            sys._base_executable, '-I', '-c', child_code, str(marker)], stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, startupinfo=startup)
                        launcher.stdin.write(b'start\n'); launcher.stdin.flush()
                    deadline = time.monotonic() + 15
                    pid = None
                    while time.monotonic() < deadline and launcher.poll() is None:
                        try: pid = int(marker.read_text()); break
                        except (OSError, ValueError): time.sleep(.05)
                    if pid is None: raise RuntimeError('Inherited-lock engine did not start')
                    engine_handle = kernel.OpenProcess(0x00100001, False, pid)  # SYNCHRONIZE | TERMINATE
                    if not engine_handle: raise RuntimeError('Could not observe owned inherited-lock engine')
                # The original owner has released its handle. Kill only the
                # owned launcher and prove the engine alone retains the lock.
                launcher.terminate(); launcher.wait(timeout=10)
                if kernel.WaitForSingleObject(engine_handle, 0) != 258:
                    raise RuntimeError('Engine did not outlive its launcher in the test')
                try:
                    with hold_music_worker_lock(data): pass
                except MusicWorkerBusyError: pass
                else: raise RuntimeError('Engine did not retain inherited lock')
                if not kernel.TerminateProcess(engine_handle, 1): raise RuntimeError('Could not stop test engine')
                if kernel.WaitForSingleObject(engine_handle, 10000) != 0: raise RuntimeError('Test engine did not exit')
                with hold_music_worker_lock(data): pass
            finally:
                if launcher is not None and launcher.poll() is None:
                    launcher.terminate(); launcher.wait(timeout=10)
                if launcher is not None and launcher.stdin is not None: launcher.stdin.close()
                if engine_handle:
                    if kernel.WaitForSingleObject(engine_handle, 0) == 258:
                        kernel.TerminateProcess(engine_handle, 1); kernel.WaitForSingleObject(engine_handle, 10000)
                    kernel.CloseHandle(engine_handle)
            crashed = enqueue('fixture-hang-crash')
            bootstrap = ("import runpy,site,sys; site.addsitedir(sys.argv.pop(1)); "
                         "sys.path.insert(0,sys.argv.pop(1)); path=sys.argv.pop(1); "
                         "sys.argv[0]=path; runpy.run_path(path,run_name='__main__')")
            backend = Path(__file__).resolve().parents[2]/'backend'
            owner = None; crashed_engine = None
            try:
                with TestClient(app) as client:
                    if client.get('/api/v1/health').status_code != 200:
                        raise RuntimeError('Application health unavailable before worker crash')
                    owner = subprocess.Popen([sys._base_executable, '-I', '-c', bootstrap,
                        sysconfig.get_path('purelib'), str(backend), str(Path(__file__).resolve()),
                        '--owner', str(data), str(fixture_binary), str(model), str(vae)],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
                    deadline = time.monotonic() + 20; crash_pid = None
                    while time.monotonic() < deadline and owner.poll() is None:
                        markers = list((data/'music-staging').glob(f'{crashed.id}-*/song.wav'))
                        try:
                            parts = markers[0].read_text().split() if markers else []
                            if len(parts) == 2 and parts[0] == 'running': crash_pid = int(parts[1]); break
                        except (OSError, ValueError): pass
                        time.sleep(.1)
                    if crash_pid is None: raise RuntimeError('Crash-test engine did not start')
                    crashed_engine = kernel.OpenProcess(0x00100001, False, crash_pid)
                    if not crashed_engine or kernel.WaitForSingleObject(crashed_engine, 0) != 258:
                        raise RuntimeError('Crash-test engine was not running')
                    owner.terminate(); owner.wait(timeout=10)
                    if kernel.WaitForSingleObject(crashed_engine, 10000) != 0:
                        raise RuntimeError('Crash-test engine survived its worker')
                    if client.get('/api/v1/health').status_code != 200:
                        raise RuntimeError('Application health failed after worker crash')
                    deadline = time.monotonic() + 40
                    while time.monotonic() < deadline:
                        queue.recover_expired()
                        if queue.get(crashed.id).status == 'interrupted': break
                        time.sleep(.5)
                    else: raise RuntimeError('Crashed job was not recovered after lease expiry')
                    if (data/'music-artifacts'/f'{crashed.id}.wav').exists():
                        raise RuntimeError('Crashed worker published an artifact')
                    if client.get(f'/api/v1/tracks/{success.id}/audio').status_code != 200:
                        raise RuntimeError('Existing audio unavailable after worker crash')
                with hold_music_worker_lock(data): pass
            finally:
                if owner is not None and owner.poll() is None: owner.terminate(); owner.wait(timeout=10)
                if crashed_engine:
                    if kernel.WaitForSingleObject(crashed_engine, 0) == 258:
                        kernel.TerminateProcess(crashed_engine, 1); kernel.WaitForSingleObject(crashed_engine, 10000)
                    kernel.CloseHandle(crashed_engine)
            print(json.dumps({'synthetic_queue_success':True, 'audio_available_via_api':True,
                              'engine_failure_recorded':True, 'invalid_output_rejected':True,
                              'running_job_cancelled':True, 'timeout_recorded':True, 'progress_recorded':True,
                              'other_worker_rejected':True, 'other_process_rejected':True,
                              'lock_released_after_cancel':True, 'engine_retains_lock_after_owner_and_launcher_exit':True,
                              'lock_released_after_engine_exit':True, 'worker_crash_engine_stopped':True,
                              'worker_crash_job_interrupted_after_expiry':True, 'app_api_survived_worker_crash':True,
                              'staging_retained':True, 'successful_request_removed':True,
                              'hardlinked_request_retained':True}), flush=True)
        finally:
            engine.dispose()


if __name__ == '__main__': main()
