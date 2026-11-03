"""The single local YuE2 build exercised on the target Linux machine.

No binary is downloaded or executed by detection. Other builds need an
explicit future installation and verification workflow.
"""
from pathlib import Path
import os
import stat
import sys

from sqlalchemy.orm import Session
from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.model_catalog import ENGINE_REVISION, REVISION, MODEL_IDS, files_for_model
from newsrs.models import MusicModelPreference
from newsrs.yue_worker import LIBRARIES, YueRuntime

LOCAL_HASHES = {
    "yue-synth": "595c96ce2806f11dfd91ac4dd86e0078bf8806b4e5d0f5553acca9eea5f3c5f6",
    "libggml.so.0": "28a963b15272a4f59c5e2560aab1db547977eb9d6fac3a69af4840a9c8b05d51",
    "libggml-base.so.0": "cfb7f23295d6357771e42c40f391d575c59d5cdca68cb2c94c70d319b36e5bb5",
    "libggml-cpu.so.0": "588cf652b416b273a0f31c2d353af96fc947d041731892ff1f931bc815d57351",
    "libggml-vulkan.so.0": "71a51b5ebfd61071759525d36bf01b5ef4c38fe95d6380d9cba3b3cd0d5f1dd6",
    "model": "41121ce97786d7795a325bcf123ca196956c03bb252c9e75384cfc1f2fc19e6b",
    "vae": "93e49dfb1970e89ad64cacb17cf13b5d05f6bb30ef7ed3adae3050bcb728638a",
}



def studio_engine_dir() -> Path:
    return Path.home() / '.local/share/localhost-recording-studio/engines/yue2.cpp/build'


def managed_engine_state() -> tuple[str, Path]:
    """Cheap structural check only; full hashes are checked before execution."""
    base = default_database_path().parent
    target = base / 'engines' / 'yue2.cpp' / ENGINE_REVISION
    if not sys.platform.startswith('linux'):
        return 'unsupported', target
    try:
        for path in (base, base / 'engines', base / 'engines' / 'yue2.cpp', target):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                return 'unsafe', target
        for name in ('yue-synth', *LIBRARIES):
            info = (target / name).lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or info.st_nlink != 1 or not 0 < info.st_size <= 512 * 1024**2 or (name == 'yue-synth' and not info.st_mode & 0o100)):
                return 'unsafe', target
        return 'present', target
    except FileNotFoundError:
        # A partially published directory is unsafe, not a signal to fall back.
        if target.exists() or target.is_symlink(): return 'unsafe', target
        return 'absent', target
    except OSError:
        return 'unsafe', target


def runtime_for_source(source: str, model_id: str = 'yue2-3b-q8_0') -> YueRuntime | None:
    if not sys.platform.startswith("linux"):
        return None
    if model_id not in MODEL_IDS:
        return None
    model_file, vae_file = files_for_model(model_id)
    root = Path.home() / ".local/share/localhost-recording-studio"
    engine_state, managed_engine = managed_engine_state()
    if engine_state == 'unsafe':
        return None
    engine_dir = managed_engine if engine_state == 'present' else studio_engine_dir()
    if source == 'local_studio':
        model_dir = root / "models/yue2-3b/gguf"
    elif source == 'managed':
        model_dir = default_database_path().parent / 'models' / 'yue2-gguf' / REVISION
        try:
            for path in (model_dir.parent.parent.parent, model_dir.parent.parent, model_dir.parent, model_dir):
                info = path.lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    return None
            for name in (model_file.name, vae_file.name):
                info = (model_dir / name).lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                    return None
        except OSError:
            return None
    else:
        return None
    hashes = LOCAL_HASHES.copy()
    if model_id != 'yue2-3b-q8_0':
        hashes.update(model=model_file.sha256)
    runtime = YueRuntime(engine_dir, model_dir / model_file.name, model_dir / vae_file.name, hashes, model_id=model_id)
    if not (engine_dir / "yue-synth").is_file() or not runtime.model.is_file() or not runtime.vae.is_file():
        return None
    return runtime


def local_recording_studio_runtime() -> YueRuntime | None:
    return runtime_for_source('local_studio')


def selected_runtime(model_id: str = 'yue2-3b-q8_0') -> YueRuntime | None:
    database = default_database_path()
    if not database.is_file():
        return None
    engine = create_sqlite_engine(database)
    try:
        with Session(engine) as session:
            preference = session.get(MusicModelPreference, 'main')
            return runtime_for_source(preference.source, model_id) if preference else None
    finally:
        engine.dispose()
