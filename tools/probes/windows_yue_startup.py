"""Exercise only a freshly built YuE2 binary on a disposable Windows runner.

No model weights, audio devices, user data, or generation are used.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import ctypes
from ctypes import wintypes
import wave


def verify_input_handles(root, executable, fixture):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from newsrs.windows_yue_inputs import ExpectedInput, InputError, verified_inputs
    model = root / 'synthetic-model.gguf'; model.write_bytes(b'synthetic model, not weights')
    vae = root / 'synthetic-vae.gguf'; vae.write_bytes(b'synthetic vae, not weights')
    def descriptor(path):
        data = path.read_bytes()
        return ExpectedInput(path, len(data), hashlib.sha256(data).hexdigest())
    expected = {'engine':descriptor(executable), 'model':descriptor(model), 'vae':descriptor(vae)}
    with verified_inputs(expected) as (paths, descriptors):
        if paths['model'] != model or os.read(descriptors['model'], 64) != model.read_bytes():
            raise RuntimeError('Verified model bytes differ')
        for operation in ("p.write_bytes(b'changed')", "p.rename(p.with_name('moved.gguf'))"):
            attempt = subprocess.run([sys.executable, '-I', '-c',
                'from pathlib import Path\nimport sys\np=Path(sys.argv[1])\n'+operation, str(model)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
            if attempt.returncode == 0:
                raise RuntimeError('Verified file could be modified or renamed')
        attempt = subprocess.run([sys.executable, '-I', '-c',
            "from pathlib import Path\nimport sys\np=Path(sys.argv[1])\np.rename(p.with_name(p.name+'-moved'))", str(root)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        if attempt.returncode == 0:
            raise RuntimeError('Verified parent directory could be renamed')
    if model.read_bytes() != b'synthetic model, not weights':
        raise RuntimeError('Test model changed')
    wrong = dict(expected, model=ExpectedInput(model, expected['model'].size, '0' * 64))
    try:
        with verified_inputs(wrong): pass
    except InputError: pass
    else: raise RuntimeError('Wrong model digest was accepted')
    link = root / 'hardlink.gguf'; os.link(model, link)
    try:
        try:
            with verified_inputs(expected): pass
        except InputError: pass
        else: raise RuntimeError('Hard-linked model was accepted')
    finally:
        link.unlink()
    target = root / 'target'; target.mkdir()
    (target / 'model.gguf').write_bytes(b'synthetic model, not weights')
    junction = root / 'redirected'
    subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'mklink', '/J', str(junction), str(target)],
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=True)
    try:
        redirected = dict(expected, model=ExpectedInput(junction/'model.gguf', expected['model'].size,
                                                         expected['model'].sha256))
        try:
            with verified_inputs(redirected): pass
        except InputError: pass
        else: raise RuntimeError('Redirected model directory was accepted')
    finally:
        junction.rmdir()
    from newsrs.windows_files import create_private_directory, hold_directory
    from newsrs.windows_yue_process import run_attempt
    from newsrs.yue_worker import YueRequest
    work = root / 'private-work'
    with hold_directory(root):
        create_private_directory(work)
    attempt = run_attempt(expected, YueRequest('Fiktivni sloka', 'synteticky test', 10), work,
                          device='CPU', timeout_seconds=30)
    if attempt != {'exit_code':1, 'timed_out':False} or (work/'song.wav').exists():
        raise RuntimeError('Managed attempt did not reject synthetic weights cleanly')
    request = json.loads((work/'request.json').read_text(encoding='utf-8'))
    if request['lyrics'] != 'Fiktivni sloka' or request['duration'] != 10:
        raise RuntimeError('Managed attempt request differs')
    timeout_work = root / 'timeout-work'
    with hold_directory(root):
        create_private_directory(timeout_work)
    fixture_expected = dict(expected, engine=descriptor(fixture))
    outcome = []; errors = []
    def timed_attempt():
        try:
            outcome.append(run_attempt(fixture_expected, YueRequest('Fiktivni sloka', '', 10), timeout_work,
                                       device='CPU', timeout_seconds=10))
        except Exception as error:
            errors.append(type(error).__name__)
    thread = threading.Thread(target=timed_attempt, daemon=True); thread.start()
    kernel = ctypes.WinDLL('kernel32.dll', use_last_error=True, winmode=0x00000800)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]; kernel.CloseHandle.restype = wintypes.BOOL
    handles = []
    try:
        marker = timeout_work / 'song.wav'
        deadline = time.monotonic() + 8
        pids = []
        while time.monotonic() < deadline and thread.is_alive():
            try:
                pids = [int(value) for value in marker.read_text().split()]
                if len(pids) == 2: break
            except (OSError, ValueError): pass
            time.sleep(.05)
        if len(pids) != 2 or pids[0] == pids[1]: raise RuntimeError('Timed process tree did not start')
        for pid in pids:
            handle = kernel.OpenProcess(0x00100000, False, pid)
            if not handle: raise RuntimeError('Could not observe owned test process')
            handles.append(handle)
            if kernel.WaitForSingleObject(handle, 0) != 258:
                raise RuntimeError('Owned test process exited before timeout')
        thread.join(timeout=20)
        if thread.is_alive() or errors or outcome != [{'exit_code':None, 'timed_out':True}]:
            raise RuntimeError('Timed attempt did not report timeout')
        if any(kernel.WaitForSingleObject(handle, 10000) != 0 for handle in handles):
            raise RuntimeError('Timed attempt left an owned process alive')
    finally:
        for handle in handles: kernel.CloseHandle(handle)
        thread.join(timeout=20)
    from newsrs.windows_yue_output import OutputError, verified_output
    output_work = root / 'output-work'
    with hold_directory(root):
        create_private_directory(output_work)
    output_file = output_work / 'song.wav'
    with wave.open(str(output_file), 'wb') as audio:
        audio.setnchannels(2); audio.setsampwidth(2); audio.setframerate(48000)
        audio.writeframes(b'\x01\x00\x02\x00' * 48000)
    content = output_file.read_bytes()
    with verified_output(output_work) as (fd, meta):
        if (meta['frames'] != 48000 or meta['channels'] != 2 or meta['sample_rate'] != 48000
                or meta['sha256'] != hashlib.sha256(content).hexdigest() or os.read(fd, 32) != content[:32]):
            raise RuntimeError('Verified synthetic output differs')
        attempt = subprocess.run([sys.executable, '-I', '-c',
            "from pathlib import Path\nimport sys\nPath(sys.argv[1]).write_bytes(b'changed')", str(output_file)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        if attempt.returncode == 0: raise RuntimeError('Held output was writable')
    output_file.write_bytes(content[:-32])
    try:
        with verified_output(output_work): pass
    except OutputError: pass
    else: raise RuntimeError('Truncated audio was accepted')
    output_file.write_bytes(content)
    extra_link = output_work / 'extra.wav'; os.link(output_file, extra_link)
    try:
        try:
            with verified_output(output_work): pass
        except OutputError: pass
        else: raise RuntimeError('Hard-linked output was accepted')
    finally:
        extra_link.unlink()
    print(json.dumps({'windows_inputs_verified':True, 'concurrent_write_and_rename_blocked':True, 'parent_rename_blocked':True,
                      'wrong_digest_rejected':True, 'hardlink_rejected':True, 'junction_rejected':True,
                      'managed_engine_rejected_fake_weights':True, 'timed_process_tree_stopped':True,
                      'synthetic_output_verified':True, 'truncated_output_rejected':True,
                      'hardlinked_output_rejected':True, 'output_write_blocked':True}), flush=True)


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 3):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    executable = Path(sys.argv[1]).resolve(strict=True)
    fixture = Path(sys.argv[2]).resolve(strict=True)
    if executable != runner / 'yue-build' / 'Release' / 'yue-synth.exe' or not executable.is_file():
        raise SystemExit('Expected the freshly built test executable.')
    if fixture != runner / 'yue-fixture' / 'Release' / 'newsrs_yue_hang.exe' or not fixture.is_file():
        raise SystemExit('Expected the freshly built test fixture.')
    with tempfile.TemporaryDirectory(prefix='newsrs-yue-probe-', dir=runner) as temporary:
        root = Path(temporary)
        verify_input_handles(root, executable, fixture)
        usage = subprocess.run([str(executable)], cwd=root, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False)
        if usage.returncode != 1 or b'Usage:' not in usage.stderr or b'--model' not in usage.stderr:
            raise RuntimeError('Unexpected startup or usage response')
        invalid = root / 'invalid.json'; invalid.write_text('{invalid', encoding='utf-8')
        output = root / 'unexpected.wav'
        failed = subprocess.run([str(executable), '--model', str(root/'missing-model.gguf'),
                                 '--vae', str(root/'missing-vae.gguf'), '--request', str(invalid),
                                 '--device', 'CPU', '--out', str(output)], cwd=root, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False)
        if failed.returncode == 0 or output.exists():
            raise RuntimeError('Invalid request unexpectedly succeeded or wrote audio')
        with executable.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        print(json.dumps({'ok':True, 'cpu_only_build':True, 'usage_checked':True,
                          'invalid_request_rejected':True, 'audio_created':False, 'sha256':digest}))


if __name__ == '__main__':
    main()
