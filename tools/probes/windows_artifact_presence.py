"""Check Windows artifact availability on a disposable hosted runner."""
import json
from hashlib import sha256
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from uuid import uuid4


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise SystemExit('Requires a disposable hosted Windows runner.')
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'backend'))
    from newsrs.tracks import _artifact_present, _snapshot_artifact
    from fastapi import HTTPException
    from newsrs.windows_files import create_private_directory, hold_directory
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='newsrs-artifact-presence-', dir=runner) as temporary:
        root = Path(temporary)
        os.environ['NEWSRS_DATA_DIR'] = str(root)
        folder = root/'music-artifacts'
        with hold_directory(root):
            create_private_directory(folder)
        artifact = SimpleNamespace(id=str(uuid4()), size_bytes=5)
        audio = folder/f'{artifact.id}.wav'
        assert not _artifact_present(artifact)
        audio.write_bytes(b'audio')
        assert _artifact_present(artifact)
        audio.write_bytes(b'wrong-size')
        assert not _artifact_present(artifact)
        audio.write_bytes(b'audio')
        link = folder/'synthetic-link'; os.link(audio, link)
        assert not _artifact_present(artifact)
        link.unlink()
        assert _artifact_present(artifact)
        artifact.sha256 = sha256(b'audio').hexdigest()
        copied = _snapshot_artifact(artifact)
        try:
            audio.write_bytes(b'other')
            os.lseek(copied, 0, os.SEEK_SET)
            assert os.read(copied, 5) == b'audio'
        finally:
            os.close(copied)
        try:
            _snapshot_artifact(artifact)
        except HTTPException as error:
            assert error.status_code == 409
        else:
            raise AssertionError('Changed artifact accepted')
    print(json.dumps({'windows_artifact_presence':True, 'size_and_hardlink_checked':True,
                      'snapshot_survives_source_change':True, 'changed_source_rejected':True}), flush=True)


if __name__ == '__main__': main()
