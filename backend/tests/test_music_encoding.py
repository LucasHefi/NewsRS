from dataclasses import replace
from hashlib import sha256
import struct
import sys
import wave
import zipfile

import pytest

from newsrs.backup_bundle import create_backup, restore_backup
from newsrs.music_encoding import flac_available
from newsrs.music_supervisor import _publish
from test_job_queue import fixture_queue


@pytest.mark.skipif(not sys.platform.startswith('linux') or not flac_available(), reason='Local FLAC worker needs libsndfile')
def test_publish_flac_losslessly_play_download_backup_restore_and_purge(tmp_path, monkeypatch):
    data = tmp_path / 'data'
    data.mkdir(mode=0o700)
    _, engine, queue, spec, client, *_ = fixture_queue(data, monkeypatch)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'local')
    assert client.get('/api/v1/music/formats').json() == {'flac_available': True}

    source = tmp_path / 'song.wav'
    samples = b''.join(struct.pack('<hh', i * 271 - 32000, 25000 - i * 311) for i in range(127)) * 400
    with wave.open(str(source), 'wb') as audio:
        audio.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        audio.writeframes(samples)
    artifacts = data / 'music-artifacts'
    artifacts.mkdir(mode=0o700)
    try:
        job, _ = queue.enqueue('compressed-test', replace(spec, audio_format='flac'))
        lease = queue.claim()
        assert lease.job.audio_format == 'flac'
        audio_path, _ = _publish(queue, job.id, lease.token, source, artifacts, audio_format=lease.job.audio_format)
        assert audio_path == artifacts / f'{job.id}.flac'
        assert list(artifacts.iterdir()) == [audio_path]
        assert queue.get(job.id).status == 'succeeded'
        encoded = audio_path.read_bytes()
        assert encoded.startswith(b'fLaC') and len(encoded) < source.stat().st_size

        track = client.get('/api/v1/tracks').json()[0]
        assert track['id'] == job.id and track['audio_format'] == 'flac' and track['file_present']
        url = f'/api/v1/tracks/{job.id}'
        native = client.get(url + '/audio?native=true', headers={'Range': 'bytes=0-8'})
        assert native.status_code == 206 and native.content == encoded[:9]
        assert native.headers['content-type'] == 'audio/flac'
        download = client.get(url + '/download')
        assert download.headers['content-disposition'].endswith('.flac"')
        assert download.content == encoded

        assert client.post(url + '/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        entries = client.post('/api/v1/playlist/entries', json={'artifact_id': job.id, 'expected_revision': 0})
        assert entries.status_code == 201
        entry = entries.json()['entries'][0]['id']
        envelope = client.get(f'/api/v1/playlist/entries/{entry}/envelope')
        assert envelope.status_code == 200 and envelope.json()['entry_id'] == entry
        assert len(envelope.json()['peaks']) == 256 and max(envelope.json()['peaks']) > .9
        pcm = client.get(f'/api/v1/playlist/entries/{entry}/audio')
        assert pcm.status_code == 200 and pcm.headers['content-type'] == 'audio/wav'
        assert pcm.content == source.read_bytes()
        assert pcm.headers['etag'] == f'"{sha256(pcm.content).hexdigest()}"'
        ranged = client.get(url + '/audio', headers={'Range': 'bytes=43-58'})
        assert ranged.status_code == 206 and ranged.content == pcm.content[43:59]

        bundle = tmp_path / 'music.zip'
        create_backup(data, bundle)
        with zipfile.ZipFile(bundle) as archive:
            assert archive.read(f'music-artifacts/{job.id}.flac') == encoded
        out = tmp_path / 'restored'
        restore_backup(bundle, out)
        assert (out / 'music-artifacts' / f'{job.id}.flac').read_bytes() == encoded

        deletion = client.request('DELETE', url, json={'expected_sequence': 1, 'permanent': True})
        assert deletion.status_code == 204
        assert not audio_path.exists()
        assert client.get('/api/v1/playlist').json()['entries'] == []
    finally:
        engine.dispose()
