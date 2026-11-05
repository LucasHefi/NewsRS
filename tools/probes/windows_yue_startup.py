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


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 2):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    executable = Path(sys.argv[1]).resolve(strict=True)
    if executable != runner / 'yue-build' / 'Release' / 'yue-synth.exe' or not executable.is_file():
        raise SystemExit('Expected the freshly built test executable.')
    with tempfile.TemporaryDirectory(prefix='newsrs-yue-probe-', dir=runner) as temporary:
        root = Path(temporary)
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
