import hashlib
import os
import stat
from threading import Event

import httpx
import pytest

from newsrs.model_catalog import ModelFile
from newsrs.model_downloads import DownloadCancelled, DownloadError, download_one


def item(data):
    return ModelFile('model.gguf', len(data), hashlib.sha256(data).hexdigest(), 'test')


@pytest.mark.parametrize('operation', ['download', 'import'])
@pytest.mark.parametrize('condition', ['valid', 'bad_digest', 'extra_link'])
def test_recover_old_interrupted_publication_only_if_verified(tmp_path, operation, condition):
    from newsrs.model_downloads import import_one
    data = b'old complete model'
    target = tmp_path / 'model.gguf'
    target.write_bytes(data if condition != 'bad_digest' else b'x' * len(data))
    target.chmod(0o600)
    partial = tmp_path / 'model.gguf.part'
    os.link(target, partial)
    if condition == 'extra_link':
        os.link(target, tmp_path / 'unrelated')
    def invoke():
        if operation == 'download':
            with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail('unexpected network'))) as client:
                download_one(client, tmp_path, item(data), Event(), lambda *_: None)
        else:
            directory = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                import_one(directory, tmp_path / 'absent-source', item(data), Event(), lambda *_: None)
            finally:
                os.close(directory)
    if condition == 'valid':
        invoke()
        assert target.read_bytes() == data and target.stat().st_nlink == 1
        assert not partial.exists()
    else:
        with pytest.raises(DownloadError):
            invoke()
        assert target.exists() and partial.exists()
        assert os.path.samefile(target, partial)


def test_model_publication_is_atomic_and_never_replaces_existing_file(tmp_path):
    from newsrs.model_downloads import _publish_model
    partial = tmp_path / 'model.gguf.part'; partial.write_bytes(b'new')
    target = tmp_path / 'model.gguf'; target.write_bytes(b'existing')
    directory = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(DownloadError, match='nebyl přepsán'):
            _publish_model(directory, partial.name, target.name)
        assert target.read_bytes() == b'existing' and partial.read_bytes() == b'new'
        target.unlink()
        _publish_model(directory, partial.name, target.name)
        assert target.read_bytes() == b'new' and not partial.exists()
        assert target.stat().st_nlink == 1
    finally:
        os.close(directory)


def test_directory_sync_failure_reports_published_model_and_allows_retry(tmp_path, monkeypatch):
    data = b'complete model'
    import newsrs.model_downloads as downloads
    real_fsync = os.fsync
    def fail_directory_sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError('synthetic sync failure')
        return real_fsync(fd)
    monkeypatch.setattr(downloads.os, 'fsync', fail_directory_sync)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=data))) as client:
        with pytest.raises(DownloadError, match='potvrzení zápisu selhalo'):
            download_one(client, tmp_path, item(data), Event(), lambda *_: None)
    assert (tmp_path / 'model.gguf').read_bytes() == data
    assert not (tmp_path / 'model.gguf.part').exists()
    monkeypatch.setattr(downloads.os, 'fsync', real_fsync)
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail('unexpected network'))) as client:
        download_one(client, tmp_path, item(data), Event(), lambda *_: None)


def test_growing_existing_model_is_rejected_with_bounded_read(tmp_path, monkeypatch):
    data = b'abcdefgh'
    path = tmp_path / 'model.gguf'
    path.write_bytes(data); path.chmod(0o600)
    real_read = os.read
    reads = []
    monkeypatch.setattr('newsrs.model_downloads.BUFFER', 4)
    def growing_read(fd, size):
        result = real_read(fd, size)
        reads.append(size)
        with path.open('ab') as output:
            output.write(b'x' * 4)
        return result
    monkeypatch.setattr('newsrs.model_downloads.os.read', growing_read)
    with httpx.Client(transport=httpx.MockTransport(lambda request: pytest.fail('Unexpected network access'))) as client:
        with pytest.raises(DownloadError):
            download_one(client, tmp_path, item(data), Event(), lambda *args: None)
    assert reads == [4, 4, 1]
    assert not (tmp_path / 'model.gguf.part').exists()


def test_windows_verifier_rejects_unbounded_growth(tmp_path, monkeypatch):
    from newsrs.windows_model_download import _verify
    path = tmp_path / 'model.gguf'
    data = b'abcdefgh'
    path.write_bytes(data)
    fd = os.open(path, os.O_RDONLY)
    real_read = os.read
    reads = []
    monkeypatch.setattr('newsrs.model_downloads.BUFFER', 4)
    def growing_read(target_fd, size):
        result = real_read(target_fd, size)
        reads.append(size)
        with path.open('ab') as output:
            output.write(b'x' * 4)
        return result
    monkeypatch.setattr('newsrs.model_downloads.os.read', growing_read)
    try:
        with pytest.raises(DownloadError):
            _verify(fd, item(data), Event(), lambda *args: None)
        assert reads == [4, 4, 1]
    finally:
        os.close(fd)


def test_resume_follows_allowed_redirect_and_verifies(tmp_path):
    data = b'0123456789' * 100
    spec = item(data)
    partial = tmp_path / 'model.gguf.part'
    partial.write_bytes(data[:120]); partial.chmod(0o600)
    calls = []
    def handle(request):
        calls.append((request.url.host, request.headers.get('range')))
        if request.url.host == 'huggingface.co':
            return httpx.Response(302, headers={'location': 'https://us.aws.cdn.hf.co/object'})
        return httpx.Response(206, headers={'content-range': f'bytes 120-{len(data)-1}/{len(data)}'}, content=data[120:])
    progress = []
    with httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=False) as client:
        download_one(client, tmp_path, spec, Event(), lambda *args: progress.append(args))
    assert calls == [('huggingface.co', 'bytes=120-'), ('us.aws.cdn.hf.co', 'bytes=120-')]
    assert (tmp_path / 'model.gguf').read_bytes() == data and not partial.exists()
    assert progress[-1][1] == 'verifying'


def test_transport_failure_resumes_from_written_bytes_and_verifies(tmp_path, monkeypatch):
    data = b'0123456789'; calls = []; progress = []
    monkeypatch.setattr('newsrs.model_downloads.BUFFER', 4)
    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield data[:4]
            raise httpx.ReadError('synthetic connection failure')
    class NoDelay(Event):
        def wait(self, timeout=None): return self.is_set()
    def handle(request):
        calls.append(request.headers.get('range'))
        if len(calls) == 1:
            return httpx.Response(200, stream=Broken())
        return httpx.Response(206, headers={'content-range': 'bytes 4-9/10'}, content=data[4:])
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        download_one(client, tmp_path, item(data), NoDelay(), lambda *args: progress.append(args))
    assert calls == [None, 'bytes=4-']
    assert (tmp_path/'model.gguf').read_bytes() == data and not (tmp_path/'model.gguf.part').exists()
    assert ('model.gguf', 'retrying', 4) in progress and progress[-1][1] == 'verifying'


def test_transport_retries_are_bounded_and_cancellation_keeps_partial(tmp_path, monkeypatch):
    monkeypatch.setattr('newsrs.model_downloads.BUFFER', 4)
    data = b'0123456789'; calls = []
    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield data[:4]
            raise httpx.ReadError('synthetic connection failure')
    class NoDelay(Event):
        def wait(self, timeout=None): return self.is_set()
    def handle(request):
        calls.append(request.headers.get('range'))
        if len(calls) == 1: return httpx.Response(200, stream=Broken())
        raise httpx.ConnectError('synthetic connection failure')
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(DownloadError, match='opakovaně selhalo'):
            download_one(client, tmp_path, item(data), NoDelay(), lambda *_: None)
    assert calls == [None, 'bytes=4-', 'bytes=4-']
    assert (tmp_path/'model.gguf.part').read_bytes() == data[:4] and not (tmp_path/'model.gguf').exists()
    calls.clear(); stop = NoDelay()
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        def report(_name, phase, _amount):
            if phase == 'retrying': stop.set()
        with pytest.raises(DownloadCancelled):
            download_one(client, tmp_path, item(data), stop, report)
    assert len(calls) == 1 and not (tmp_path/'model.gguf').exists()


def test_resume_after_transport_failure_rejects_bad_range_without_further_retry(tmp_path, monkeypatch):
    monkeypatch.setattr('newsrs.model_downloads.BUFFER', 4)
    data = b'0123456789'; calls = []
    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield data[:4]
            raise httpx.ReadError('synthetic failure')
    class NoDelay(Event):
        def wait(self, timeout=None): return self.is_set()
    def handle(request):
        calls.append(request.headers.get('range'))
        if len(calls) == 1: return httpx.Response(200, stream=Broken())
        return httpx.Response(206, headers={'content-range': 'bytes 3-9/10'}, content=data[3:])
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(DownloadError, match='neplatné pokračování'):
            download_one(client, tmp_path, item(data), NoDelay(), lambda *_: None)
    assert calls == [None, 'bytes=4-']
    assert (tmp_path/'model.gguf.part').read_bytes() == data[:4] and not (tmp_path/'model.gguf').exists()


def test_real_local_http_disconnect_resumes_and_checks_file(tmp_path, monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import socket
    from threading import Thread

    data = bytes(range(256)) * 128
    received = []
    monkeypatch.setattr('newsrs.model_downloads.BUFFER', 1024)
    class Server(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def log_message(self, *_args): pass
        def do_GET(self):
            request_range = self.headers.get('Range')
            received.append(request_range)
            if request_range is None:
                self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers()
                self.wfile.write(data[:4096]); self.wfile.flush()
                self.connection.shutdown(socket.SHUT_RDWR); self.connection.close()
            else:
                start = int(request_range.removeprefix('bytes=').removesuffix('-'))
                self.send_response(206); self.send_header('Content-Length', str(len(data) - start))
                self.send_header('Content-Range', f'bytes {start}-{len(data)-1}/{len(data)}'); self.end_headers()
                self.wfile.write(data[start:]); self.wfile.flush()
    class LocalTransport(httpx.BaseTransport):
        def __init__(self, port): self.port = port; self.inner = httpx.HTTPTransport()
        def handle_request(self, request):
            assert request.url.host == 'huggingface.co'
            target = request.url.copy_with(scheme='http', host='127.0.0.1', port=self.port)
            return self.inner.handle_request(httpx.Request(request.method, target, headers=request.headers))
        def close(self): self.inner.close()
    server = ThreadingHTTPServer(('127.0.0.1', 0), Server)
    thread = Thread(target=server.serve_forever, daemon=True); thread.start()
    progress = []
    try:
        with httpx.Client(transport=LocalTransport(server.server_port), timeout=5) as client:
            download_one(client, tmp_path, item(data), Event(), lambda *args: progress.append(args))
        assert received == [None, 'bytes=4096-']
        assert ('model.gguf', 'retrying', 4096) in progress
        assert (tmp_path/'model.gguf').read_bytes() == data and not (tmp_path/'model.gguf.part').exists()
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=5)


def test_range_ignored_restarts_and_invalid_remote_never_publishes(tmp_path):
    data = b'good payload'
    spec = item(data)
    partial = tmp_path / 'model.gguf.part'; partial.write_bytes(data[:3]); partial.chmod(0o600)
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=data))) as client:
        download_one(client, tmp_path, spec, Event(), lambda *_: None)
    assert (tmp_path / 'model.gguf').read_bytes() == data
    (tmp_path / 'model.gguf').unlink()
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(302, headers={'location': 'http://127.0.0.1/private'}))) as client:
        with pytest.raises(DownloadError): download_one(client, tmp_path, spec, Event(), lambda *_: None)
    assert not (tmp_path / 'model.gguf').exists()
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b'bad payload!'))) as client:
        with pytest.raises(DownloadError): download_one(client, tmp_path, spec, Event(), lambda *_: None)
    assert not (tmp_path / 'model.gguf').exists() and partial.exists()


def test_corrupt_full_partial_can_be_reset_and_downloaded(tmp_path, monkeypatch):
    from newsrs.model_downloads import discard_partials, managed_directory_fd
    base = tmp_path / 'data'; base.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(base))
    data = b'valid model bytes'; spec = item(data)
    monkeypatch.setattr('newsrs.model_downloads.FILES', (spec,))
    directory = managed_directory_fd()
    try:
        fd = os.open(spec.name + '.part', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        os.write(fd, b'x' * len(data)); os.close(fd)
        requests = []
        def handler(request):
            requests.append(request)
            return httpx.Response(200, content=data)
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(DownloadError, match='Začít přípravu souborů znovu'):
                download_one(client, directory, spec, Event(), lambda *args: None)
            assert requests == []
            assert os.stat(spec.name + '.part', dir_fd=directory).st_size == len(data)
            with pytest.raises(FileNotFoundError): os.stat(spec.name, dir_fd=directory)
            assert discard_partials() == len(data)
            download_one(client, directory, spec, Event(), lambda *args: None)
        assert len(requests) == 1
        fd = os.open(spec.name, os.O_RDONLY, dir_fd=directory)
        try: assert os.read(fd, len(data) + 1) == data
        finally: os.close(fd)
        with pytest.raises(FileNotFoundError): os.stat(spec.name + '.part', dir_fd=directory)
    finally:
        os.close(directory)


def test_partial_symlink_and_existing_file_are_never_overwritten(tmp_path):
    data = b'valid bytes'; spec = item(data)
    outside = tmp_path / 'outside'; outside.write_bytes(b'untouched')
    (tmp_path / 'model.gguf.part').symlink_to(outside)
    with httpx.Client(transport=httpx.MockTransport(lambda request: pytest.fail('unexpected network'))) as client:
        with pytest.raises(DownloadError): download_one(client, tmp_path, spec, Event(), lambda *_: None)
    assert outside.read_bytes() == b'untouched'
    (tmp_path / 'model.gguf.part').unlink()
    target = tmp_path / 'model.gguf'; target.write_bytes(b'wrong'); target.chmod(0o600)
    with httpx.Client(transport=httpx.MockTransport(lambda request: pytest.fail('unexpected network'))) as client:
        with pytest.raises(DownloadError): download_one(client, tmp_path, spec, Event(), lambda *_: None)
    assert target.read_bytes() == b'wrong'


def test_cancellation_leaves_partial_resumable(tmp_path):
    data = b'abcdef'; spec = item(data); stop = Event(); stop.set()
    with httpx.Client(transport=httpx.MockTransport(lambda request: pytest.fail('unexpected network'))) as client:
        with pytest.raises(DownloadCancelled): download_one(client, tmp_path, spec, stop, lambda *_: None)
    assert not (tmp_path / 'model.gguf').exists()
    assert (tmp_path / 'model.gguf.part').exists()


def test_cancel_while_waiting_for_full_response_preserves_partial(tmp_path):
    data = b'0123456789'; spec = item(data); stop = Event()
    partial = tmp_path / 'model.gguf.part'; partial.write_bytes(data[:4]); partial.chmod(0o600)
    requests = []
    def full_after_cancel(request):
        requests.append(request.headers.get('range'))
        stop.set()
        return httpx.Response(200, content=data)
    with httpx.Client(transport=httpx.MockTransport(full_after_cancel)) as client:
        with pytest.raises(DownloadCancelled): download_one(client, tmp_path, spec, stop, lambda *_: None)
    assert requests == ['bytes=4-'] and partial.read_bytes() == data[:4]
    assert not (tmp_path / spec.name).exists()
    stop.clear()
    def resumed(request):
        assert request.headers.get('range') == 'bytes=4-'
        return httpx.Response(206, headers={'Content-Range':'bytes 4-9/10'}, content=data[4:])
    with httpx.Client(transport=httpx.MockTransport(resumed)) as client:
        download_one(client, tmp_path, spec, stop, lambda *_: None)
    assert (tmp_path / spec.name).read_bytes() == data and not partial.exists()


def test_real_http_cancel_during_delayed_headers_preserves_partial(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    data = b'0123456789'; stop = Event(); received = Event(); release = Event()
    partial = tmp_path / 'model.gguf.part'; partial.write_bytes(data[:4]); partial.chmod(0o600)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args): pass
        def do_GET(self):
            assert self.headers.get('Range') == 'bytes=4-'
            received.set()
            if not release.wait(5): return
            self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers()
            try: self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError): pass
    class LocalTransport(httpx.BaseTransport):
        def __init__(self, port): self.port = port; self.inner = httpx.HTTPTransport()
        def handle_request(self, request):
            assert request.url.host == 'huggingface.co'
            target = request.url.copy_with(scheme='http', host='127.0.0.1', port=self.port)
            return self.inner.handle_request(httpx.Request(request.method, target, headers=request.headers))
        def close(self): self.inner.close()
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        with httpx.Client(transport=LocalTransport(server.server_port), timeout=5) as client:
            with ThreadPoolExecutor(max_workers=1) as pool:
                task = pool.submit(download_one, client, tmp_path, item(data), stop, lambda *_: None)
                assert received.wait(5)
                stop.set(); release.set()
                with pytest.raises(DownloadCancelled): task.result(timeout=5)
        assert partial.read_bytes() == data[:4] and not (tmp_path / 'model.gguf').exists()
    finally:
        release.set(); server.shutdown(); server.server_close(); thread.join(timeout=5)


def test_catalog_license_gate_and_source_revision(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from test_job_queue import fixture_queue
    from newsrs.models_api import manager

    _, _, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    catalog = client.get('/api/v1/models').json()
    assert catalog['disk_reserve_bytes'] == 128 * 1024 * 1024
    assert catalog['selected_source'] == 'local_studio' and catalog['preference_revision'] == 0
    assert catalog['license_acknowledged'] is False and catalog['sources'][1]['files'][0]['integrity'] == 'not_checked'
    assert client.post('/api/v1/models/download').status_code == 409
    assert client.post('/api/v1/models/acknowledgment', json={'acknowledge': False}).status_code == 422
    assert client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code == 200
    assert client.get('/api/v1/models').json()['license_acknowledged'] is True
    monkeypatch.setattr('newsrs.models_api.runtime_for_source', lambda source: object())
    monkeypatch.setattr('newsrs.models_api.verified_files', lambda runtime: nullcontext(object()))
    monkeypatch.setattr('newsrs.models_api.verify_unchanged', lambda files: None)
    assert client.post('/api/v1/models/select', json={'source': 'managed', 'expected_revision': 1}).status_code == 409
    selected = client.post('/api/v1/models/select', json={'source': 'managed', 'expected_revision': 0})
    assert selected.status_code == 200 and selected.json()['preference_revision'] == 1
    assert client.post('/api/v1/models/select', json={'source': 'local_studio', 'expected_revision': 0}).status_code == 409
    monkeypatch.setattr(manager, 'start', lambda: None)
    assert client.post('/api/v1/models/download').status_code == 202


def test_catalog_free_space_uses_actual_model_volume_or_existing_parent(tmp_path, monkeypatch):
    from collections import namedtuple
    from newsrs import models_api

    usage = namedtuple('usage', 'total used free')
    queried = []
    def disk_usage(path):
        queried.append(path)
        return usage(1000, 0, len(queried) * 100)
    monkeypatch.setattr(models_api.shutil, 'disk_usage', disk_usage)
    base = tmp_path / 'data'; base.mkdir()
    assert models_api._model_storage_free(base) == 100
    assert queried[-1] == base
    models = base / 'models'; models.mkdir()
    assert models_api._model_storage_free(base) == 200
    assert queried[-1] == models
    target = models / 'yue2-gguf' / models_api.REVISION
    target.mkdir(parents=True)
    assert models_api._model_storage_free(base) == 300
    assert queried[-1] == target
    target.rmdir()
    target.symlink_to(tmp_path, target_is_directory=True)
    assert models_api._model_storage_free(base) is None
    assert len(queried) == 3


def test_catalog_reports_free_space_at_managed_model_directory(tmp_path, monkeypatch):
    from collections import namedtuple
    from newsrs import models_api
    from test_job_queue import fixture_queue

    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        target = models_api.default_database_path().parent / 'models' / 'yue2-gguf' / models_api.REVISION
        target.mkdir(parents=True, exist_ok=True)
        queried = []
        usage = namedtuple('usage', 'total used free')
        def disk_usage(path):
            queried.append(path)
            return usage(1000, 0, 321)
        monkeypatch.setattr(models_api.shutil, 'disk_usage', disk_usage)
        response = client.get('/api/v1/models')
        assert response.status_code == 200 and response.json()['disk_free_bytes'] == 321
        assert queried == [target]
    finally:
        engine.dispose()


def test_private_directory_refuses_symlink_and_partial_hardlink(tmp_path, monkeypatch):
    from newsrs.model_downloads import managed_directory_fd
    base = tmp_path / 'data'; base.mkdir(mode=0o700)
    outside = tmp_path / 'outside'; outside.mkdir(mode=0o700)
    (base / 'models').symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(base))
    with pytest.raises(DownloadError): managed_directory_fd()
    assert not list(outside.iterdir())
    (base / 'models').unlink()
    root_fd = managed_directory_fd(); os.close(root_fd)
    secret = tmp_path / 'secret'; secret.write_bytes(b'untouched'); secret.chmod(0o600)
    partial = tmp_path / 'model.gguf.part'; os.link(secret, partial)
    with httpx.Client(transport=httpx.MockTransport(lambda request: pytest.fail('unexpected network'))) as client:
        with pytest.raises(DownloadError): download_one(client, tmp_path, item(b'new bytes'), Event(), lambda *_: None)
    assert secret.read_bytes() == b'untouched'


def test_one_download_manager_holds_cross_instance_lock(tmp_path, monkeypatch):
    from newsrs.model_downloads import DownloadManager
    base = tmp_path / 'data'; base.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(base))
    monkeypatch.setattr('newsrs.model_downloads.FILES', (item(b'content'),))
    entered, release = Event(), Event()
    def hold(_client, _directory, _file, _cancel, _report):
        entered.set()
        assert release.wait(5)
    monkeypatch.setattr('newsrs.model_downloads.download_one', hold)
    first, second = DownloadManager(), DownloadManager()
    first.start()
    try:
        assert entered.wait(5)
        assert second.status()['external'] is True and second.status()['running'] is True
        with pytest.raises(DownloadError, match='jiné instanci'):
            second.start('import')
    finally:
        release.set()
        first._thread.join(5)
    assert first.status()['state'] == 'complete'


def test_reset_discards_only_private_partial_files(tmp_path, monkeypatch):
    from newsrs.model_downloads import discard_partials, managed_directory_fd
    base = tmp_path / 'data'; base.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(base))
    monkeypatch.setattr('newsrs.model_downloads.FILES', (item(b'content'),))
    fd = managed_directory_fd()
    try:
        for name, content in [('model.gguf', b'finished'), ('model.gguf.part', b'partial')]:
            file_fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
            os.write(file_fd, content); os.close(file_fd)
        assert discard_partials() == 7
        assert os.stat('model.gguf', dir_fd=fd).st_size == 8
        with pytest.raises(FileNotFoundError): os.stat('model.gguf.part', dir_fd=fd)
    finally:
        os.close(fd)


def test_catalog_hashes_match_the_runtime_manifest():
    from newsrs.model_catalog import FILES
    from newsrs.music_runtime import LOCAL_HASHES
    assert FILES[0].sha256 == LOCAL_HASHES['model']
    assert FILES[1].sha256 == LOCAL_HASHES['vae']


def test_rejects_invalid_range_and_filename(tmp_path):
    data = b'0123456789'; spec = item(data)
    partial = tmp_path / 'model.gguf.part'; partial.write_bytes(data[:4]); partial.chmod(0o600)
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(206, headers={'content-range': 'bytes 3-9/10'}, content=data[4:]))) as client:
        with pytest.raises(DownloadError): download_one(client, tmp_path, spec, Event(), lambda *_: None)
    assert partial.read_bytes() == data[:4] and not (tmp_path / 'model.gguf').exists()
    bad = ModelFile('../outside.gguf', len(data), hashlib.sha256(data).hexdigest(), 'test')
    with httpx.Client(transport=httpx.MockTransport(lambda request: pytest.fail('unexpected network'))) as client:
        with pytest.raises(DownloadError): download_one(client, tmp_path, bad, Event(), lambda *_: None)


def test_insufficient_disk_fails_before_network(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from newsrs.model_downloads import DownloadManager
    base = tmp_path / 'data'; base.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(base))
    monkeypatch.setattr('newsrs.model_downloads.FILES', (item(b'content'),))
    monkeypatch.setattr('newsrs.model_downloads.os.fstatvfs', lambda _fd: SimpleNamespace(f_bavail=0, f_frsize=4096))
    monkeypatch.setattr('newsrs.model_downloads.download_one', lambda *_: pytest.fail('unexpected download'))
    manager = DownloadManager()
    with pytest.raises(DownloadError, match='není dost místa'):
        manager.start()
    assert not manager.status()['running']


def test_import_resumes_valid_partial_and_rechecks_existing(tmp_path):
    from newsrs.model_downloads import import_one
    data = b'local model content' * 100
    spec = item(data)
    source = tmp_path / 'source'; source.mkdir()
    target = tmp_path / 'target'; target.mkdir()
    (source / spec.name).write_bytes(data)
    partial = target / (spec.name + '.part'); partial.write_bytes(data[:37]); partial.chmod(0o600)
    fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
    try:
        progress = []
        import_one(fd, source, spec, Event(), lambda *args: progress.append(args))
        assert (target / spec.name).read_bytes() == data and not partial.exists()
        assert [phase for _, phase, _ in progress] == ['copying', 'verifying']
        (source / spec.name).unlink()
        import_one(fd, source, spec, Event(), lambda *_: None)
        (target / spec.name).write_bytes(b'bad')
        with pytest.raises(DownloadError, match='nebyl přepsán'):
            import_one(fd, source, spec, Event(), lambda *_: None)
        assert (target / spec.name).read_bytes() == b'bad'
    finally:
        os.close(fd)


def test_import_rejects_mismatching_partial_bad_source_and_links(tmp_path):
    from newsrs.model_downloads import import_one
    data = b'the valid model'; spec = item(data)
    source = tmp_path / 'source'; source.mkdir()
    target = tmp_path / 'target'; target.mkdir()
    original = source / spec.name; original.write_bytes(data)
    partial = target / (spec.name + '.part'); partial.write_bytes(b'wrong'); partial.chmod(0o600)
    fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(DownloadError, match='Rozpracovaný soubor neodpovídá'):
            import_one(fd, source, spec, Event(), lambda *_: None)
        assert partial.read_bytes() == b'wrong'
        partial.unlink()
        original.write_bytes(b'x' * len(data))
        with pytest.raises(DownloadError, match='kontrolní součet'):
            import_one(fd, source, spec, Event(), lambda *_: None)
        assert not (target / spec.name).exists()
        partial.unlink()
        original.unlink(); original.symlink_to(tmp_path / 'elsewhere')
        with pytest.raises(DownloadError):
            import_one(fd, source, spec, Event(), lambda *_: None)
        assert not partial.exists()
    finally:
        os.close(fd)


def test_import_rejects_fifo_target_without_waiting(tmp_path):
    from newsrs.model_downloads import import_one
    source = tmp_path / 'source'; source.mkdir()
    target = tmp_path / 'target'; target.mkdir()
    os.mkfifo(target / 'model.gguf')
    fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(DownloadError):
            import_one(fd, source, item(b'data'), Event(), lambda *_: None)
    finally:
        os.close(fd)


def test_import_cancellation_keeps_resumable_partial(tmp_path, monkeypatch):
    from newsrs.model_downloads import import_one
    data = b'data'; spec = item(data)
    source = tmp_path / 'source'; source.mkdir()
    target = tmp_path / 'target'; target.mkdir()
    (source / spec.name).write_bytes(data)
    fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
    stop = Event()
    monkeypatch.setattr('newsrs.model_downloads.BUFFER', 2)
    try:
        with pytest.raises(DownloadCancelled):
            import_one(fd, source, spec, stop, lambda *_: stop.set())
        assert not (target / spec.name).exists()
        assert (target / (spec.name + '.part')).read_bytes() == data[:2]
        stop.clear()
        import_one(fd, source, spec, stop, lambda *_: None)
        assert (target / spec.name).read_bytes() == data
    finally:
        os.close(fd)


@pytest.mark.parametrize('operation', ['download', 'import'])
def test_cancel_after_verification_keeps_complete_partial_resumable(tmp_path, monkeypatch, operation):
    import newsrs.model_downloads as downloads
    data = b'fully checked synthetic model'
    spec = item(data)
    target = tmp_path / 'target'; target.mkdir()
    source = tmp_path / 'source'; source.mkdir(); (source / spec.name).write_bytes(data)
    stop = Event()
    original = downloads._digest
    def cancel_after_digest(*args):
        digest = original(*args)
        stop.set()
        return digest
    monkeypatch.setattr(downloads, '_digest', cancel_after_digest)
    def run():
        if operation == 'download':
            with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=data))) as client:
                download_one(client, target, spec, stop, lambda *_: None)
        else:
            directory = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
            try: downloads.import_one(directory, source, spec, stop, lambda *_: None)
            finally: os.close(directory)
    with pytest.raises(DownloadCancelled): run()
    assert not (target / spec.name).exists()
    assert (target / (spec.name + '.part')).read_bytes() == data
    stop.clear(); monkeypatch.setattr(downloads, '_digest', original)
    run()
    assert (target / spec.name).read_bytes() == data
    assert not (target / (spec.name + '.part')).exists()


def test_import_endpoint_requires_acknowledgment(tmp_path, monkeypatch):
    from test_job_queue import fixture_queue
    from newsrs.models_api import manager
    _, _, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    assert client.post('/api/v1/models/import-local').status_code == 409
    assert client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code == 200
    calls = []
    monkeypatch.setattr(manager, 'start', lambda operation: calls.append(operation))
    assert client.post('/api/v1/models/import-local').status_code == 202
    assert calls == ['import']


def test_import_manager_publishes_through_api(tmp_path, monkeypatch):
    from test_job_queue import fixture_queue
    from newsrs.models_api import manager
    _, _, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    data = b'model from studio'; spec = item(data)
    home = tmp_path / 'home'
    source = home / '.local/share/localhost-recording-studio/models/yue2-3b/gguf'
    source.mkdir(parents=True)
    (source / spec.name).write_bytes(data)
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr('newsrs.model_downloads.FILES', (spec,))
    assert client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code == 200
    assert client.post('/api/v1/models/import-local').status_code == 202
    manager._thread.join(5)
    status = manager.status()
    assert not status['running'] and status['state'] == 'complete' and status['operation'] == 'import'
    from newsrs.model_downloads import REVISION
    assert (tmp_path / 'models/yue2-gguf' / REVISION / spec.name).read_bytes() == data
