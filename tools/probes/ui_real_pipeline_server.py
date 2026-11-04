#!/usr/bin/env python3
"""Serve disposable NewsRS data and a private local text model for the UI pipeline probe."""
import argparse
import json
import os
from pathlib import Path
import socket
import signal
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]


def stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try: process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--disposable-test-data', type=Path, required=True)
    parser.add_argument('--ollama-install', type=Path, required=True)
    parser.add_argument('--ollama-models', type=Path, required=True)
    parser.add_argument('--text-model', required=True)
    parser.add_argument('--backend-root', type=Path, default=ROOT / 'backend')
    parser.add_argument('--web-root', type=Path, default=ROOT / 'frontend/dist')
    args = parser.parse_args()
    backend = args.backend_root.resolve(strict=True); web = args.web_root.resolve(strict=True)
    if not (backend / 'newsrs/main.py').is_file() or not (web / 'index.html').is_file():
        parser.error('Backend or web files are missing.')
    sys.path.insert(0, str(backend))
    data = args.disposable_test_data
    if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
        parser.error('An empty, absolute test directory is required.')
    install, models = args.ollama_install.resolve(strict=True), args.ollama_models.resolve(strict=True)
    if not (install / 'bin/ollama').is_file() or not models.is_dir(): parser.error('Local model files are absent.')
    os.environ['NEWSRS_DATA_DIR'] = str(data)
    os.environ['NEWSRS_MUSIC_WORKER_MODE'] = 'external'
    from fastapi.testclient import TestClient
    import httpx
    from newsrs.main import app
    from newsrs.local_ui import mount_web
    from newsrs.migrate import upgrade_database
    from newsrs.music_watch_status import observe
    from newsrs.rss_fetch import FeedResponse
    from obs_deb_yue_concurrency import gpu_child
    import newsrs.refresh
    import uvicorn
    upgrade_database(data / 'newsrs.sqlite3')
    with TestClient(app, client=('127.0.0.1', 12345)) as client:
        if client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code != 200:
            raise RuntimeError('Test-only acknowledgment failed')
        catalog = client.get('/api/v1/models').json()
        if client.post('/api/v1/models/select', json={'source':'local_studio','expected_revision':catalog['preference_revision']}).status_code != 200:
            raise RuntimeError('Test-only model selection failed')
    xml = ('<rss><channel><item><guid>ui-pipeline-1</guid><title>Ve městě otevřeli knihovnu</title>'
           '<description>Fiktivní zpráva: město dnes otevřelo veřejnou knihovnu.</description></item></channel></rss>').encode('utf-8')
    newsrs.refresh.fetch_feed = lambda url, **kwargs: FeedResponse(200, xml, None, None, url)
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1', 0)); model_port = reserve.getsockname()[1]
    model_url = f'http://127.0.0.1:{model_port}'
    cmd = ['bwrap','--die-with-parent','--unshare-all','--share-net','--new-session',
           '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
           '--symlink','usr/bin','/bin','--proc','/proc','--dev','/dev','--tmpfs','/tmp',
           '--dir','/opt','--ro-bind',str(install),'/opt/ollama','--ro-bind',str(models),'/models',
           '--clearenv','--setenv','HOME','/tmp','--setenv','PATH','/usr/bin:/bin',
           '--setenv','OLLAMA_HOST',model_url.removeprefix('http://'),'--setenv','OLLAMA_MODELS','/models',
           '--setenv','OLLAMA_NO_CLOUD','1','--setenv','CUDA_VISIBLE_DEVICES','-1','/opt/ollama/bin/ollama','serve']
    llm = watcher = None
    stop_sampling = threading.Event(); gpu_samples = []
    def sample_gpu():
        while not stop_sampling.is_set():
            pid = gpu_child(os.getpid())
            if pid is not None:
                try:
                    result = subprocess.run(['nvidia-smi', '--query-compute-apps=pid,used_gpu_memory',
                        '--format=csv,noheader,nounits'], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=2)
                    if result.returncode == 0:
                        for row in result.stdout.splitlines():
                            fields = [field.strip() for field in row.split(',')]
                            if len(fields) == 2 and fields[0] == str(pid) and fields[1].isdigit():
                                gpu_samples.append(int(fields[1]))
                except (OSError, subprocess.SubprocessError):
                    pass
            stop_sampling.wait(.25)
    sampler = threading.Thread(target=sample_gpu, daemon=True)
    try:
        llm = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(200):
            if llm.poll() is not None: raise RuntimeError('Text model service stopped')
            try:
                with httpx.Client(trust_env=False, timeout=1) as http:
                    response = http.get(model_url + '/api/tags')
                    if response.status_code == 200:
                        if args.text_model not in [item['name'] for item in response.json()['models']]:
                            raise RuntimeError('Text model is missing')
                        break
            except httpx.HTTPError: time.sleep(.1)
        else: raise RuntimeError('Text model service did not start')
        env = os.environ.copy(); env['PYTHONPATH'] = str(backend)
        watcher = subprocess.Popen([sys.executable, '-m','newsrs.music_watch','--run','--poll-seconds','1'],
                                   env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if watcher.poll() is not None: raise RuntimeError('Music watcher stopped')
            if observe(data)['state'] == 'recent': break
            time.sleep(.05)
        else: raise RuntimeError('Music watcher did not start')
        sampler.start()
        @app.get('/__test/gpu-observation')
        def gpu_observation():
            return {'owned_gpu_samples': len(gpu_samples), 'max_mib': max(gpu_samples, default=None)}
        @app.post('/__test/stop-text-service')
        def stop_text():
            nonlocal llm
            stop(llm); llm = None
            return {'stopped': True}
        listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
        origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
        app.state.desktop_origin = origin
        mount_web(app, web)
        class ProbeServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets)
                if self.started:
                    print(json.dumps({'origin':origin,'model_endpoint':model_url,'text_model':args.text_model}), flush=True)
        # Uvicorn re-raises SIGTERM on shutdown. Preserve cleanup of the two
        # owned children by making its restored handler a no-op.
        previous = signal.signal(signal.SIGTERM, lambda _signal, _frame: None)
        try:
            ProbeServer(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
        finally:
            signal.signal(signal.SIGTERM, previous)
    finally:
        stop_sampling.set()
        if sampler.is_alive(): sampler.join(timeout=4)
        stop(watcher); stop(llm)
        (data / 'cleanup.json').write_text(json.dumps({'watcher_stopped': watcher is None or watcher.poll() is not None,
            'llm_stopped': llm is None or llm.poll() is not None, 'watcher_status': observe(data)['state']}))


if __name__ == '__main__': main()
