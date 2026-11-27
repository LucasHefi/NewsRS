#!/usr/bin/env python3
"""Opt-in Linux model-space test in a private mount namespace with disposable data."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event

ROOT = Path(__file__).resolve().parents[2]


def resume_after_full_volume(root: Path, target: Path, operation: str) -> int:
    import httpx
    from newsrs.model_catalog import ModelFile
    from newsrs.model_downloads import DownloadError, download_one, import_one

    content = bytes(range(256)) * (10 * 1024 * 1024 // 256)
    spec = ModelFile(f'synthetic-{operation}.gguf', len(content), sha256(content).hexdigest(), 'test')
    partial = target / (spec.name + '.part')
    published = target / spec.name
    ranges = []

    def mock_response(request):
        start = request.headers.get('Range')
        ranges.append(start)
        if start is None:
            return httpx.Response(200, content=content)
        offset = int(start.removeprefix('bytes=').removesuffix('-'))
        return httpx.Response(206, content=content[offset:],
                              headers={'Content-Range': f'bytes {offset}-{len(content)-1}/{len(content)}'})

    source = root / 'synthetic-source'
    source.mkdir(exist_ok=True)
    (source / spec.name).write_bytes(content)
    filler = target / 'synthetic-space-pressure'
    filler.write_bytes(b'\0' * (8 * 1024 * 1024))
    directory = os.open(target, os.O_RDONLY | os.O_DIRECTORY)
    cancel = Event()

    def prepare():
        if operation == 'import':
            import_one(directory, source, spec, cancel, lambda *_: None)
        else:
            with httpx.Client(transport=httpx.MockTransport(mock_response)) as client:
                download_one(client, directory, spec, cancel, lambda *_: None)

    try:
        try:
            prepare()
        except DownloadError as error:
            if 'došlo místo' not in str(error):
                raise
        else:
            raise RuntimeError(f'{operation} unexpectedly fit on the temporary filesystem')
        retained = partial.stat().st_size
        if not 0 < retained < len(content) or published.exists() or partial.read_bytes() != content[:retained]:
            raise RuntimeError(f'{operation} did not preserve a valid unpublished partial')
        filler.unlink()
        prepare()
        if partial.exists() or published.read_bytes() != content:
            raise RuntimeError(f'{operation} did not publish the verified result')
        if operation == 'download' and ranges != [None, f'bytes={retained}-']:
            raise RuntimeError('The retry did not request exactly the remaining bytes')
        published.unlink()
        return retained
    finally:
        os.close(directory)


def child(root: Path, parent_ns: int, parent_net: int):
    if (os.geteuid() != 0 or os.stat('/proc/self/ns/mnt').st_ino == parent_ns
            or os.stat('/proc/self/ns/net').st_ino == parent_net):
        raise RuntimeError('Private root-mapped mount and network namespaces are required')
    if root.parent != Path('/tmp') or not root.name.startswith('newsrs-model-volume-') or not root.is_dir() or any(root.iterdir()):
        raise RuntimeError('A new, empty disposable directory is required')
    subprocess.run(['mount', '--make-rprivate', '/'], check=True, timeout=5)
    data = root / 'data'
    mountpoint = data / 'models'
    mountpoint.mkdir(parents=True, mode=0o700)
    data.chmod(0o700)
    subprocess.run(['mount', '-t', 'tmpfs', '-o', 'size=16m,mode=700', 'tmpfs', str(mountpoint)], check=True, timeout=5)
    try:
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        sys.path.insert(0, str(ROOT / 'backend'))
        from fastapi.testclient import TestClient
        from newsrs.db import default_database_path
        from newsrs.migrate import upgrade_database
        from newsrs.model_catalog import REVISION
        from newsrs.main import app

        upgrade_database(default_database_path())
        with TestClient(app) as client:
            first = client.get('/api/v1/models')
            if first.status_code != 200:
                raise RuntimeError('Model catalog unavailable')
            initial = first.json()['disk_free_bytes']
            actual = shutil.disk_usage(mountpoint).free
            parent_free = shutil.disk_usage(data).free
            if initial != actual or parent_free == actual:
                raise RuntimeError('Catalog did not use the mounted model filesystem')
            target = mountpoint / 'yue2-gguf' / REVISION
            target.mkdir(parents=True, mode=0o700)
            target.parent.chmod(0o700)
            with (target / 'synthetic-space-consumer').open('xb') as output:
                output.write(b'\0' * (1024 * 1024)); output.flush(); os.fsync(output.fileno())
            second = client.get('/api/v1/models')
            new_free = shutil.disk_usage(target).free
            if second.status_code != 200 or second.json()['disk_free_bytes'] != new_free or new_free > initial - 1024 * 1024:
                raise RuntimeError('Catalog did not reflect space used on mounted model filesystem')
            if client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code != 200:
                raise RuntimeError('Temporary test acknowledgment failed')
            refused = client.post('/api/v1/models/download', json={'model': 'yue2-3b-q8_0'})
            if refused.status_code != 409 or 'není dost místa' not in refused.json().get('detail', '') or list(target.glob('*.part')):
                raise RuntimeError(f'Insufficient mounted space was not rejected before starting: {refused.status_code} {refused.json()}')
            retained = {operation: resume_after_full_volume(root, target, operation)
                        for operation in ('download', 'import')}
            print(json.dumps({'ok': True, 'private_mount_namespace': True, 'temporary_filesystem': 'tmpfs',
                'catalog_equals_mounted_volume': True, 'different_parent_free_space': True,
                'catalog_tracks_actual_consumption': True, 'initial_free_bytes': initial,
                'free_after_synthetic_mebibyte': new_free, 'insufficient_space_rejected': True,
                'private_network_namespace': True, 'test_acknowledgment_only': True, 'user_data_used': False,
                'disk_full_during_transfer_reported': True, 'retained_partial_bytes': retained,
                'both_operations_resumed_and_verified': True, 'remote_download_used': False}))
    finally:
        subprocess.run(['umount', str(mountpoint)], check=True, timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-mount-test', action='store_true')
    parser.add_argument('--child-dir', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--parent-ns', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--parent-net', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != 'linux' or not args.run_isolated_mount_test:
        parser.error('Explicit opt-in on Linux is required')
    if args.child_dir:
        if not args.child_dir.is_absolute() or args.parent_ns is None or args.parent_net is None:
            parser.error('Invalid isolated child')
        child(args.child_dir, args.parent_ns, args.parent_net)
        return
    with tempfile.TemporaryDirectory(prefix='newsrs-model-volume-', dir='/tmp') as directory:
        command = ['unshare', '--user', '--map-root-user', '--mount', '--net', '--fork', sys.executable,
                   str(Path(__file__).resolve()), '--run-isolated-mount-test', '--child-dir', directory,
                   '--parent-ns', str(os.stat('/proc/self/ns/mnt').st_ino), '--parent-net', str(os.stat('/proc/self/ns/net').st_ino)]
        subprocess.run(command, check=True, timeout=60)


if __name__ == '__main__':
    main()
