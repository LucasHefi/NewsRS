"""Windows manager for explicit preparation of pinned model files.

Generation and model removal are separate capabilities. Directory handles
and the cooperating preparation lock are held for the complete transfer.
"""
from contextlib import ExitStack
from pathlib import Path
from threading import Event, Lock, Thread

import httpx

from newsrs.db import default_database_path
from newsrs.model_catalog import MODEL_IDS, REVISION, files_for_model


class WindowsDownloadManager:
    def __init__(self):
        self._guard = Lock()
        self._thread = None
        self._cancel = Event()
        self._state = 'idle'
        self._file = None
        self._bytes = 0
        self._error = None
        self._model = None
        self._client_factory = httpx.Client

    def _directory(self):
        return default_database_path().parent.absolute() / 'models' / 'yue2-gguf' / REVISION

    def status(self):
        from newsrs.windows_bridge_lock import hold_model_preparation_lock, ModelPreparationBusyError
        from newsrs.windows_files import hold_directory_tree, require_private_directory_acl
        with self._guard:
            running = bool(self._thread and self._thread.is_alive())
            result = {'state':self._state, 'file':self._file, 'bytes':self._bytes, 'error':self._error,
                      'running':running, 'external':False, 'operation':'download' if self._model else None, 'model':self._model}
        if running:
            return result
        directory = self._directory()
        try:
            if not directory.exists() or not (directory / '.model-preparation.lock').exists():
                return result
            with hold_directory_tree(Path(directory.anchor), directory):
                require_private_directory_acl(directory)
                with hold_model_preparation_lock(directory):
                    return result
        except ModelPreparationBusyError:
            return {'state':'external', 'file':None, 'bytes':0, 'error':None,
                    'running':True, 'external':True, 'operation':None, 'model':None}
        except OSError:
            return {'state':'unknown', 'file':None, 'bytes':0, 'error':None,
                    'running':True, 'external':True, 'operation':None, 'model':None}

    def start(self, operation='download', model_id='yue2-3b-q8_0'):
        from newsrs.model_downloads import DownloadError
        from newsrs.windows_bridge_lock import hold_model_preparation_lock, ModelPreparationBusyError
        from newsrs.windows_files import create_private_directory, hold_directory, hold_directory_tree, require_private_directory_acl
        if operation != 'download':
            raise DownloadError('Převzetí místních modelů není na Windows zatím dostupné.')
        if model_id not in MODEL_IDS:
            raise DownloadError('Neznámá varianta modelu.')
        with self._guard:
            if self._thread and self._thread.is_alive():
                raise DownloadError('Příprava modelů již probíhá.')
            stack = ExitStack()
            try:
                base = default_database_path().parent.absolute()
                stack.enter_context(hold_directory_tree(Path(base.anchor), base))
                require_private_directory_acl(base)
                directory = base
                for part in ('models', 'yue2-gguf', REVISION):
                    directory = directory / part
                    try: create_private_directory(directory)
                    except FileExistsError: pass
                    stack.enter_context(hold_directory(directory))
                    require_private_directory_acl(directory)
                stack.enter_context(hold_model_preparation_lock(directory))
                cancel = Event()
                self._cancel = cancel
                self._state = 'starting'; self._file = None; self._bytes = 0; self._error = None; self._model = model_id
                self._thread = Thread(target=self._run, args=(directory, files_for_model(model_id), cancel, stack),
                                      daemon=True, name='newsrs-windows-model-download')
                self._thread.start()
            except ModelPreparationBusyError:
                stack.close()
                raise DownloadError('Příprava modelů již probíhá v jiné instanci aplikace.') from None
            except Exception:
                stack.close(); self._thread = None
                self._state = 'failed'; self._error = 'Přípravu modelu se nepodařilo spustit.'
                raise

    def _report(self, name, phase, amount):
        with self._guard:
            self._file = name; self._state = phase; self._bytes = amount

    def _run(self, directory, files, cancel, stack):
        from newsrs.model_downloads import DownloadCancelled, DownloadError
        from newsrs.windows_model_download import download_one
        try:
            with self._client_factory(follow_redirects=False, timeout=httpx.Timeout(30, connect=10), trust_env=True) as client:
                for item in files:
                    download_one(client, directory, item, cancel, self._report)
            with self._guard: self._state = 'complete'; self._file = None; self._bytes = 0
        except DownloadCancelled:
            with self._guard: self._state = 'cancelled'; self._file = None; self._bytes = 0
        except Exception as error:
            with self._guard:
                self._state = 'failed'; self._file = None; self._bytes = 0
                self._error = str(error) if isinstance(error, DownloadError) else 'Příprava modelu se nezdařila.'
        finally:
            stack.close()

    def cancel(self):
        with self._guard:
            if not self._thread or not self._thread.is_alive(): return False
            self._cancel.set()
            return True

    def close(self):
        with self._guard:
            thread = self._thread
            self._cancel.set()
        if thread: thread.join(timeout=5)

    def clear_failure(self):
        with self._guard:
            if not self._thread or not self._thread.is_alive():
                self._state = 'idle'; self._file = None; self._bytes = 0; self._error = None; self._model = None
