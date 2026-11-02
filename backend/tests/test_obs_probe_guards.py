import json
from pathlib import Path
import subprocess
import sys


PROBES = Path(__file__).resolve().parents[2] / 'tools' / 'probes'


def test_historical_obs_launchers_refuse_to_run(tmp_path):
    for script in ('obs_integration_smoke.py', 'obs_flatpak_smoke.py', 'obs_yue_concurrency.py'):
        result = subprocess.run([sys.executable, str(PROBES / script), str(tmp_path / 'not-used')],
                                cwd=tmp_path, capture_output=True, text=True, timeout=5)
        assert result.returncode == 2
        assert 'isolation must be proven' in result.stderr
        assert list(tmp_path.iterdir()) == []


def test_websocket_probe_rejects_mutations_before_connection(tmp_path):
    for unsafe in ({'test_vst_path': '/tmp/fake'}, {'test_record_directory': '/tmp/fake'}, {'test_record_directory': None}):
        data = {'port': 0, 'password': 'not-a-real-secret', **unsafe}
        result = subprocess.run([sys.executable, str(PROBES / 'obs_websocket_probe.py')], input=json.dumps(data),
                                cwd=tmp_path, capture_output=True, text=True, timeout=5)
        assert result.returncode == 2
        assert 'mutation probes disabled' in result.stderr and 'not-a-real-secret' not in result.stderr
        assert list(tmp_path.iterdir()) == []


def test_vst3_internal_processes_refuse_default_jack(tmp_path, monkeypatch):
    for key in ('JACK_DEFAULT_SERVER', 'JACK_NO_START_SERVER', 'NEWSRS_TEST_ROOT', 'NEWSRS_TEST_HOST_PIDFILE'):
        monkeypatch.delenv(key, raising=False)
    for command in ('host', 'measure'):
        result = subprocess.run([sys.executable, str(PROBES / 'vst3_dummy_recovery.py'), command],
                                cwd=tmp_path, capture_output=True, text=True, timeout=5)
        assert result.returncode == 2
        assert 'isolated named JACK server' in result.stderr
        assert list(tmp_path.iterdir()) == []
