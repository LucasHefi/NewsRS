"""Experimental, explicitly provisioned ACE-Step 1.5 Linux subprocess.

The operator supplies the offline checkout and environment. Five large model
files are pinned by digest and open descriptors; the remainder of the Python
environment is not independently audited. This is not an installer.
"""
from contextlib import contextmanager
from dataclasses import dataclass
try:
    import fcntl
except ImportError:
    fcntl = None
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys

from newsrs.yue_worker import (RunningYue, SandboxExitUnconfirmed, WorkerError, YueRequest,
                               _hash_fd, _sandbox_reaper, _signature)

REVISION = 'ca1e85fe9430179831e6bc6be790c332190a3866'
MODEL_ID = 'acestep-v15-turbo'
WEIGHTS = {
    'Qwen3-Embedding-0.6B/model.safetensors': '0437e45c94563b09e13cb7a64478fc406947a93cb34a7e05870fc8dcd48e23fd',
    'Qwen3-Embedding-0.6B/tokenizer.json': 'def76fb086971c7867b829c23a26261e38d9d74e02139253b38aeb9df8b4b50a',
    'acestep-v15-turbo/model.safetensors': '3f6e0797fad420a39bd33979eb6e840e30989e34a3794e843d23b60ec6e422d7',
    'acestep-v15-turbo/silence_latent.pt': 'a778e9dd942f5e8b2c09c55370782d318834432b03dabbcdf70e6ed49ad6358b',
    'vae/diffusion_pytorch_model.safetensors': 'da17edb604c40deaf09e9b24974e590d1ca83a374070e5d0884cfa4bed9a99b0',
}


@dataclass(frozen=True)
class AceRuntime:
    root: Path
    model_id: str = MODEL_ID


@dataclass(frozen=True)
class VerifiedAce:
    root: Path
    python_alias: Path
    python_root: Path
    descriptors: dict[str, int]
    signatures: dict[str, tuple[int, int, int, int, int]]


def verify_unchanged(files: VerifiedAce):
    if any(_signature(os.fstat(fd)) != files.signatures[name] for name, fd in files.descriptors.items()):
        raise WorkerError('Soubor modelu ACE-Step se během práce změnil.')


@contextmanager
def verified_files(runtime: AceRuntime):
    if not sys.platform.startswith('linux') or runtime.model_id != MODEL_ID:
        raise WorkerError('ACE-Step worker je dostupný pouze pro vyzkoušený model a Linux.')
    root = runtime.root.resolve(strict=True)
    if not (root / '.git').is_dir() or (root / '.git').is_symlink():
        raise WorkerError('Prostředí ACE-Step musí mít vlastní adresář historie.')
    python = root / '.venv/bin/python'
    if not python.is_symlink():
        raise WorkerError('Chybí očekávané prostředí ACE-Step.')
    link = Path(os.readlink(python))
    if not link.is_absolute() or link.parent.name != 'bin':
        raise WorkerError('Odkaz prostředí ACE-Step není podporován.')
    alias = link.parent.parent
    python_root = alias.resolve(strict=True)
    if not (python_root / 'bin' / link.name).is_file():
        raise WorkerError('Interpret ACE-Step není dostupný.')
    git_env = {'PATH':'/usr/bin:/bin', 'LANG':'C.UTF-8', 'GIT_CONFIG_GLOBAL':'/dev/null',
               'GIT_CONFIG_NOSYSTEM':'1', 'GIT_OPTIONAL_LOCKS':'0', 'GIT_TERMINAL_PROMPT':'0'}
    git = ['git', '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null', '-C', str(root)]
    try:
        head = subprocess.run([*git, 'rev-parse', 'HEAD'], env=git_env, capture_output=True, text=True, timeout=10, check=True)
        subprocess.run([*git, 'diff', '--quiet', '--no-ext-diff', '--no-textconv', 'HEAD', '--', 'acestep'],
                       env=git_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        raise WorkerError('Revizi ACE-Step nelze ověřit.') from None
    if head.stdout.strip() != REVISION:
        raise WorkerError('Revize ACE-Step neodpovídá vyzkoušené verzi.')
    descriptors = {}; signatures = {}
    try:
        checkpoints = (root / 'checkpoints').resolve(strict=True)
        if not checkpoints.is_relative_to(root):
            raise WorkerError('Model ACE-Step musí být v zadaném adresáři.')
        for name, digest in WEIGHTS.items():
            path = (checkpoints / name).resolve(strict=True)
            if not path.is_relative_to(checkpoints):
                raise WorkerError('Soubor modelu je mimo zadaný adresář.')
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW); descriptors[name] = fd
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or _hash_fd(fd) != digest:
                raise WorkerError('Kontrolní součet modelu ACE-Step nesouhlasí.')
            after = os.fstat(fd)
            if _signature(before) != _signature(after):
                raise WorkerError('Soubor modelu se během kontroly změnil.')
            signatures[name] = _signature(after)
        yield VerifiedAce(root, alias, python_root, descriptors, signatures)
    finally:
        for fd in descriptors.values(): os.close(fd)


def start_verified(files: VerifiedAce, request: YueRequest, work_dir: Path, *, worker_lock_fd: int | None = None):
    if fcntl is None or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal') or request.prevent_early_end:
        raise WorkerError('Bezpečné sledování nebo volba ACE-Step není dostupná.')
    work = work_dir.resolve(strict=True)
    if not work.is_dir() or any(work.iterdir()) or work.is_relative_to(files.root) or files.root.is_relative_to(work):
        raise WorkerError('Pracovní složka musí být prázdná a oddělená od enginu.')
    verify_unchanged(files)
    work.chmod(0o700)
    request_fd = os.open(work / 'request.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(request_fd, 'w', encoding='utf-8') as output:
        json.dump({'lyrics':request.lyrics, 'style':request.style, 'duration_seconds':request.duration_seconds,
                   'steps':request.steps, 'seed':request.seed}, output, ensure_ascii=False)
    log_fd = os.open(work / 'worker.log', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    log = os.fdopen(log_fd, 'w+b'); info_read = info_write = driver_fd = None; process = None
    try:
        code = Path(__file__).with_name('acestep_process.py').read_bytes()
        driver_fd = os.memfd_create('newsrs-acestep-driver', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        view = memoryview(code)
        while view:
            n = os.write(driver_fd, view)
            if n <= 0: raise OSError('short driver write')
            view = view[n:]
        os.lseek(driver_fd, 0, os.SEEK_SET)
        fcntl.fcntl(driver_fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SEAL | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_WRITE)
        info_read, info_write = os.pipe2(os.O_CLOEXEC)
        command = ['/usr/bin/bwrap', '--info-fd', str(info_write), '--unshare-all', '--die-with-parent',
            '--ro-bind','/usr','/usr','--ro-bind','/lib','/lib','--ro-bind','/lib64','/lib64',
            '--ro-bind','/etc/ld.so.cache','/etc/ld.so.cache','--ro-bind',str(files.python_root),str(files.python_alias),
            '--ro-bind',str(files.root),'/work','--tmpfs','/work/.git','--proc','/proc','--dev','/dev',
            '--ro-bind-data',str(driver_fd),'/newsrs-driver.py']
        for name, fd in files.descriptors.items(): command += ['--ro-bind-fd',str(fd),'/work/checkpoints/'+name]
        command += ['--ro-bind',str(files.root/'acestep/models/turbo/configuration_acestep_v15.py'),'/work/checkpoints/acestep-v15-turbo/configuration_acestep_v15.py',
            '--ro-bind',str(files.root/'acestep/models/turbo/modeling_acestep_v15_turbo.py'),'/work/checkpoints/acestep-v15-turbo/modeling_acestep_v15_turbo.py',
            '--bind',str(work),'/output',
            '--dev-bind','/dev/nvidia0','/dev/nvidia0','--dev-bind','/dev/nvidiactl','/dev/nvidiactl',
            '--dev-bind','/dev/nvidia-uvm','/dev/nvidia-uvm','--tmpfs','/tmp','--chdir','/work','--clearenv',
            '--setenv','PATH','/usr/bin:/bin','--setenv','USER','newsrs','--setenv','PYTHONPATH','/work',
            '--setenv','PYTHONNOUSERSITE','1','--setenv','PYTHONUNBUFFERED','1','--setenv','XDG_CACHE_HOME','/tmp/cache',
            '--setenv','HF_HOME','/tmp/hf','--setenv','HF_HUB_OFFLINE','1','--setenv','TRANSFORMERS_OFFLINE','1',
            '--setenv','HF_HUB_DISABLE_TELEMETRY','1','--setenv','ACESTEP_CHECKPOINTS_DIR','/work/checkpoints',
            '--setenv','TOKENIZERS_PARALLELISM','false','--setenv','NUMBA_CACHE_DIR','/tmp/numba',
            '--setenv','MPLCONFIGDIR','/tmp/mpl','/work/.venv/bin/python','/newsrs-driver.py']
        passed = tuple(files.descriptors.values()) + (driver_fd, info_write)
        if worker_lock_fd is not None:
            if type(worker_lock_fd) is not int or worker_lock_fd < 3 or not stat.S_ISREG(os.fstat(worker_lock_fd).st_mode):
                raise WorkerError('Zámek pracovního procesu není platný.')
            command[1:1] = ['--sync-fd',str(worker_lock_fd)]; passed += (worker_lock_fd,)
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True, pass_fds=passed)
        os.close(info_write); info_write = None
        reaper_fd = _sandbox_reaper(process, info_read)
    except Exception as error:
        if process is not None:
            try:
                if process.poll() is None: os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)
            except (OSError, subprocess.SubprocessError): pass
        log.close()
        if process is not None: raise SandboxExitUnconfirmed('Ukončení izolovaného hudebního procesu nelze potvrdit.') from error
        raise
    finally:
        for fd in (info_read, info_write, driver_fd):
            if fd is not None: os.close(fd)
    return RunningYue(process, log, reaper_fd)
