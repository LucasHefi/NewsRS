#!/usr/bin/env python3
"""Opt-in synthetic VST3 effect exercising the real host and compensation.

Compiles only the repository's test fixture against a supplied local SDK,
loads it in the existing guarded subprocess, and uses temporary synthetic WAVs.
It does not use a sound device or an external plugin.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import wave

from newsrs.vst3_process import IsolatedVst3Process, Vst3Error, scan_vst3_classes
from newsrs.vst3_render import RenderError, render_wav

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'backend/tests/fixtures/vst3_delay_fixture.cpp'
FIXED = '4E5253544553544C4154454E43593031'
CHANGING = '4E5253544553544C4154454E43593032'
EXCESSIVE = '4E5253544553544C4154454E43593033'


def verify_application_preview(root, host, plugin, pcm):
    """Use the real API and a synthetic approved artifact in temporary data."""
    from fastapi.testclient import TestClient
    from pytest import MonkeyPatch
    sys.path.insert(0, str(ROOT / 'backend/tests'))
    from test_job_queue import fixture_queue
    from newsrs.job_queue import JobSpec
    from newsrs.main import app

    data = root / 'application-data'
    data.mkdir(mode=0o700)
    with MonkeyPatch.context() as patch:
        _, engine, queue, spec, setup, *_ = fixture_queue(data, patch)
        try:
            job, _ = queue.enqueue('synthetic-vst3-delay', JobSpec(spec.lyric_revision_id, 'yue2', 'test', 5, 42))
            lease = queue.claim()
            folder = data / 'music-artifacts'
            folder.mkdir(mode=0o700)
            source = folder / f'{job.id}.wav'
            with wave.open(str(source), 'wb') as output:
                output.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
                output.writeframes(pcm)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            queue.finish_artifact(job.id, lease.token, digest, {'bytes':source.stat().st_size, 'frames':2051,
                'sample_rate':48000, 'channels':2, 'sample_width':2})
            if setup.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision':'approved','expected_sequence':0}).status_code != 201:
                raise RuntimeError('Synthetic track approval failed.')
            client = TestClient(app, client=('127.0.0.1', 12345))
            try:
                paths = {'host_path':str(host), 'plugin_path':str(plugin), 'confirmed':True}
                scanned = client.post('/api/v1/vst3/scan', json=paths)
                if scanned.status_code != 200:
                    raise RuntimeError('Application scan failed: ' + str(scanned.status_code))
                signature = scanned.json()['snapshot_signature']
                request = {**paths, 'artifact_id':job.id, 'expected_decision_sequence':1,
                           'class_id':FIXED, 'snapshot_signature':signature}
                response = client.post('/api/v1/vst3/preview', json=request)
                if response.status_code != 200 or response.headers.get('x-newsrs-latency-samples') != '513':
                    raise RuntimeError('Application preview or latency metadata failed.')
                with wave.open(io.BytesIO(response.content), 'rb') as audio:
                    if audio.getnframes() != 2051 or audio.readframes(2051) != pcm:
                        raise RuntimeError('Application did not compensate the VST3 effect.')
                bad = client.post('/api/v1/vst3/preview', json={**request, 'class_id':CHANGING})
                if bad.status_code != 409:
                    raise RuntimeError('Application accepted changing VST3 latency.')
                if (hashlib.sha256(source.read_bytes()).hexdigest() != digest or
                    setup.get('/api/v1/playlist').json()['entries'] or
                    setup.get(f'/api/v1/tracks/{job.id}/decisions').json()[0]['decision'] != 'approved'):
                    raise RuntimeError('Application changed the source, approval, or playlist.')
                return True
            finally:
                client.close()
        finally:
            setup.close()
            engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-vst3', action='store_true')
    parser.add_argument('--sdk-dir', type=Path, required=True)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--host-sha256', required=True)
    args = parser.parse_args()
    if not args.run_synthetic_vst3:
        parser.error('Explicit --run-synthetic-vst3 is required.')
    host = args.host.resolve(strict=True)
    digest = hashlib.sha256(host.read_bytes()).hexdigest()
    if not re.fullmatch('[0-9a-f]{64}', args.host_sha256) or digest != args.host_sha256:
        parser.error('Host hash does not match.')
    sdk = args.sdk_dir.resolve(strict=True)
    sources = ('pluginterfaces/base/funknown.cpp', 'pluginterfaces/base/coreiids.cpp',
               'public.sdk/source/vst/vstinitiids.cpp')
    if not sdk.is_dir() or not all((sdk / path).is_file() for path in sources):
        parser.error('Supplied VST3 SDK is incomplete.')
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-latency-fixture-') as directory:
        root = Path(directory)
        plugin = root / 'DelayFixture.vst3'
        binary = plugin / 'Contents/x86_64-linux/DelayFixture.so'
        binary.parent.mkdir(parents=True)
        subprocess.run(['/usr/bin/g++', '-std=c++17', '-O2', '-g0', '-fPIC', '-shared', '-I', str(sdk),
                        str(SOURCE), *(str(sdk / path) for path in sources), '-o', str(binary)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=120)
        for _ in range(8):
            classes = scan_vst3_classes(host, plugin)
            if len(classes) != 3 or {item['class_id'] for item in classes} != {FIXED, CHANGING, EXCESSIVE}:
                raise RuntimeError('The test VST3 classes were not found exactly once.')
        source, output = root / 'input.wav', root / 'output.wav'
        values = [value for i in range(2051) for value in (i - 1025, 1025 - i)]
        pcm = struct.pack('<' + 'h' * len(values), *values)
        with wave.open(str(source), 'wb') as writer:
            writer.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
            writer.writeframes(pcm)
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        result = render_wav(source, output, host=host, plugin=plugin, class_id=FIXED)
        with wave.open(str(output), 'rb') as reader:
            same = reader.getnframes() == 2051 and reader.readframes(2051) == pcm
        if not same or result['latency_samples'] != 513 or result['latency_compensated'] is not True:
            raise RuntimeError('VST3 delay was not compensated exactly.')
        if hashlib.sha256(source.read_bytes()).hexdigest() != before:
            raise RuntimeError('The original synthetic WAV changed.')
        changed = root / 'changed.wav'
        try:
            render_wav(source, changed, host=host, plugin=plugin, class_id=CHANGING)
        except RenderError:
            pass
        else:
            raise RuntimeError('Changing VST3 latency was not rejected.')
        if changed.exists() or list(root.glob('.newsrs-vst3-*')):
            raise RuntimeError('Changing latency left a partial or final output.')
        try:
            with IsolatedVst3Process(host, plugin, EXCESSIVE):
                raise RuntimeError('Excessive latency was accepted.')
        except Vst3Error:
            pass
        api_preview = verify_application_preview(root, host, plugin, pcm)
        print(json.dumps({'ok':True, 'synthetic_vst3_effect':True, 'host_sha256':digest,
                          'fixture_source_sha256':hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
                          'fixture_binary_sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),
                          'successful_independent_scans':8, 'declared_latency_samples':result['latency_samples'], 'input_frames':2051,
                          'output_frames':result['frames'], 'output_matches_input_after_compensation':same,
                          'dynamic_latency_rejected':True, 'excessive_latency_rejected':True,
                          'original_unchanged':True, 'partial_output_absent':True, 'application_preview_verified':api_preview,
                          'system_configuration_changed':False}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
