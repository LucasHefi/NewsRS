"""Test internal Windows model downloads using only synthetic HTTP responses."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event
from unittest.mock import patch

import httpx


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 1):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    from newsrs.model_catalog import ModelFile
    from newsrs.model_downloads import DownloadCancelled, DownloadError
    from newsrs.windows_files import create_private_directory, hold_directory
    from newsrs.windows_model_download import download_one, _prepare_files, _verify
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='newsrs-windows-model-', dir=runner) as temporary:
        parent = Path(temporary); target = parent/'models'
        with hold_directory(parent): create_private_directory(target)
        # Simulate a continuously growing file without changing sharing modes on Windows.
        probe_path = parent/'bounded-verify.gguf'
        probe_data = b'abcdefgh'; probe_path.write_bytes(probe_data)
        probe_fd = os.open(probe_path, os.O_RDONLY | os.O_BINARY)
        try:
            spec = ModelFile(probe_path.name, len(probe_data), hashlib.sha256(probe_data).hexdigest(), 'test')
            with patch('newsrs.model_downloads.BUFFER', 4), patch('newsrs.model_downloads.os.read', side_effect=[b'abcd', b'efgh', b'x']) as reads:
                try: _verify(probe_fd, spec, Event(), lambda *args: None)
                except DownloadError: pass
                else: raise RuntimeError('Growing model verification was accepted')
                if [call.args[1] for call in reads.call_args_list] != [4, 4, 1]:
                    raise RuntimeError('Model verification exceeded expected bytes')
        finally: os.close(probe_fd)
        probe_path.unlink()
        print(json.dumps({'bounded_growing_verification':True}), flush=True)
        content = (b'NewsRS-synthetic-model-' * 100000) + b'end'
        item = ModelFile('synthetic.gguf', len(content), hashlib.sha256(content).hexdigest(), 'test')
        observed = []; mode = ['short']
        class BrokenStream(httpx.SyncByteStream):
            def __iter__(self):
                yield content[:1024*1024]
                raise httpx.ReadError('synthetic interrupted connection')
        def handler(request):
            observed.append(request.headers.get('range'))
            if mode[0] == 'cancel-ignored-range':
                cancel.set()
                return httpx.Response(200, content=content)
            if mode[0] == 'transient':
                if request.headers.get('range') is None:
                    return httpx.Response(200, stream=BrokenStream())
                start = int(request.headers['range'].removeprefix('bytes=').removesuffix('-'))
                return httpx.Response(206, headers={'Content-Range':f'bytes {start}-{len(content)-1}/{len(content)}'}, content=content[start:])
            if mode[0] == 'short': return httpx.Response(200, content=content[:100000])
            if mode[0] == 'invalid-range': return httpx.Response(206, headers={'Content-Range':'bytes 1-2/3'}, content=b'xx')
            if mode[0] == 'resume':
                start = int(request.headers['range'].removeprefix('bytes=').removesuffix('-'))
                return httpx.Response(206, headers={'Content-Range':f'bytes {start}-{len(content)-1}/{len(content)}'}, content=content[start:])
            return httpx.Response(200, content=content)
        cancel = Event(); report = lambda *_: None
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            corrupt_item = ModelFile('corrupt.gguf', len(content), item.sha256, 'test')
            corrupt_partial = target/(corrupt_item.name+'.part'); corrupt_partial.write_bytes(b'x' * len(content))
            try: download_one(client, target, corrupt_item, cancel, report)
            except DownloadError as error:
                if 'Začít přípravu souborů znovu' not in str(error): raise RuntimeError('Missing reset guidance') from error
            else: raise RuntimeError('Corrupt completed partial was accepted')
            if not corrupt_partial.is_file() or (target/corrupt_item.name).exists() or observed:
                raise RuntimeError('Corrupt partial handling changed files or used the network')
            corrupt_partial.unlink()
            print(json.dumps({'corrupt_partial_preserved_and_reset_guidance':True}), flush=True)
            try: download_one(client, target, item, cancel, report)
            except DownloadError: pass
            else: raise RuntimeError('Short download unexpectedly succeeded')
            partial = target/(item.name+'.part'); final = target/item.name
            if partial.read_bytes() != content[:100000] or final.exists():
                raise RuntimeError('Incomplete download was not retained')
            mode[0] = 'invalid-range'
            try: download_one(client, target, item, cancel, report)
            except DownloadError: pass
            else: raise RuntimeError('Invalid range was accepted')
            if partial.read_bytes() != content[:100000]: raise RuntimeError('Invalid range changed partial')
            mode[0] = 'resume'; download_one(client, target, item, cancel, report)
            print(json.dumps({'phase':'first_resume', 'files':sorted(path.name for path in target.iterdir()),
                              'range':observed[-1]}), flush=True)
            if final.read_bytes() != content or partial.exists() or observed[-1] != 'bytes=100000-':
                raise RuntimeError('Resumed download differs')
            before = len(observed); download_one(client, target, item, cancel, report)
            if len(observed) != before: raise RuntimeError('Verified existing model was redownloaded')
            wrong = ModelFile(item.name, item.size, '0'*64, 'test')
            try: download_one(client, target, wrong, cancel, report)
            except DownloadError: pass
            else: raise RuntimeError('Wrong existing model digest was accepted')
            if final.read_bytes() != content: raise RuntimeError('Existing model was changed')
            cancelled = ModelFile('cancelled.gguf', len(content), item.sha256, 'test')
            mode[0] = 'full'
            def stop_after_first(_name, phase, count):
                if phase == 'downloading' and count >= 1024*1024: cancel.set()
            try: download_one(client, target, cancelled, cancel, stop_after_first)
            except DownloadCancelled: pass
            else: raise RuntimeError('Cancellation was not honored')
            cancelled_part = target/(cancelled.name+'.part')
            if not cancelled_part.is_file() or (target/cancelled.name).exists():
                raise RuntimeError('Cancelled partial was not retained')
            cancel.clear(); mode[0] = 'resume'
            try: download_one(client, target, cancelled, cancel, report)
            except DownloadError as error:
                print(json.dumps({'phase':'cancel_resume_failed', 'message':str(error),
                                  'files':sorted(path.name for path in target.iterdir()),
                                  'range':observed[-1]}), flush=True)
                raise
            if (target/cancelled.name).read_bytes() != content:
                raise RuntimeError('Cancelled download did not resume correctly')
            pending = ModelFile('pending-cancel.gguf', len(content), item.sha256, 'test')
            pending_part = target/(pending.name+'.part'); pending_part.write_bytes(content[:100000])
            mode[0] = 'cancel-ignored-range'
            try: download_one(client, target, pending, cancel, report)
            except DownloadCancelled: pass
            else: raise RuntimeError('Cancellation while waiting for response was ignored')
            if pending_part.read_bytes() != content[:100000] or (target/pending.name).exists():
                raise RuntimeError('Cancellation while waiting changed the partial')
            cancel.clear(); mode[0] = 'resume'
            download_one(client, target, pending, cancel, report)
            if (target/pending.name).read_bytes() != content or observed[-1] != 'bytes=100000-':
                raise RuntimeError('Partial did not resume after cancellation')
            # Cancellation after the digest must still leave the verified part
            # available for a later retry rather than publish it as complete.
            import newsrs.windows_model_download as windows_download
            late = ModelFile('late-cancel.gguf', len(content), item.sha256, 'test')
            original_verify = windows_download._verify
            def stop_after_verification(*args):
                original_verify(*args)
                cancel.set()
            mode[0] = 'full'
            with patch.object(windows_download, '_verify', stop_after_verification):
                try: download_one(client, target, late, cancel, report)
                except DownloadCancelled: pass
                else: raise RuntimeError('Late cancellation was not honored')
            if (target/late.name).exists() or (target/(late.name+'.part')).read_bytes() != content:
                raise RuntimeError('Late cancellation did not preserve the partial')
            cancel.clear(); before = len(observed)
            download_one(client, target, late, cancel, report)
            if (target/late.name).read_bytes() != content or len(observed) != before:
                raise RuntimeError('Verified partial did not resume without another download')
            transient = ModelFile('transient.gguf', len(content), item.sha256, 'test')
            progress = []; before = len(observed); mode[0] = 'transient'
            download_one(client, target, transient, Event(), lambda *args: progress.append(args))
            if (observed[before:] != [None, 'bytes=1048576-'] or (target/transient.name).read_bytes() != content
                    or not any(phase == 'retrying' and count == 1048576 for _, phase, count in progress)):
                raise RuntimeError('Automatic transport recovery failed')
            linked = ModelFile('linked.gguf', len(content), item.sha256, 'test')
            partial_link = target/(linked.name+'.part'); os.link(final, partial_link)
            try:
                try: download_one(client, target, linked, cancel, report)
                except DownloadError: pass
                else: raise RuntimeError('Hard-linked partial was accepted')
            finally: partial_link.unlink()
            for index in range(6):
                name = f'synthetic-{index}-' + ('x' * index) + '.gguf'
                variant = ModelFile(name, len(content), item.sha256, 'test')
                mode[0] = 'full'; download_one(client, target, variant, cancel, report)
                if (target/name).read_bytes() != content:
                    raise RuntimeError('Published model filename or content differs')
            expected_names = {item.name, cancelled.name, pending.name, late.name, transient.name} | {f'synthetic-{i}-' + ('x' * i) + '.gguf' for i in range(6)}
            if {path.name for path in target.iterdir()} != expected_names:
                raise RuntimeError('Published model produced an unexpected filename')
            coordinated = parent/'coordinated'
            with hold_directory(parent): create_private_directory(coordinated)
            first = ModelFile('first.gguf', len(content), item.sha256, 'test')
            second = ModelFile('second.gguf', len(content), item.sha256, 'test')
            checked = [False]
            def check_competitor(_name, phase, count):
                if checked[0] or phase != 'downloading': return
                checked[0] = True
                try: _prepare_files(client, coordinated, (second,), Event(), report)
                except DownloadError as error:
                    if 'jiné instanci' not in str(error): raise
                else: raise RuntimeError('Concurrent preparation in the same process was accepted')
                code = ("import sys\nfrom pathlib import Path\n"
                        "from newsrs.windows_bridge_lock import hold_model_preparation_lock, ModelPreparationBusyError\n"
                        "try:\n with hold_model_preparation_lock(Path(sys.argv[1])): pass\n"
                        "except ModelPreparationBusyError: sys.exit(0)\n"
                        "sys.exit(1)\n")
                result = subprocess.run([sys.executable, '-c', code, str(coordinated)], timeout=30)
                if result.returncode: raise RuntimeError('Another process acquired the preparation lock')
            mode[0] = 'full'
            _prepare_files(client, coordinated, (first, second), Event(), check_competitor)
            if not checked[0] or any((coordinated / entry.name).read_bytes() != content for entry in (first, second)):
                raise RuntimeError('Coordinated preparation failed')
            _prepare_files(client, coordinated, (first, second), Event(), report)
        print(json.dumps({'short_download_retained':True, 'invalid_range_rejected':True,
                          'range_resume_verified':True, 'transport_retry_verified':True, 'existing_file_preserved':True,
                          'cancellation_resumed':True, 'pending_response_cancellation_resumed':True, 'late_cancellation_resumed':True, 'hardlinked_partial_rejected':True,
                          'multiple_exact_names_verified':True,
                          'two_file_preparation_and_process_exclusion':True}), flush=True)


if __name__ == '__main__': main()
