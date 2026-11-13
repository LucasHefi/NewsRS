import asyncio
import base64
from hashlib import sha256
import json
import logging
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from newsrs.main import app
from newsrs.obs_status import ObsProblem, _summarize, _render_stats, get_snapshot


class FakeObs:
    def __init__(self, *, auth=True, fail_request=None, wrong_id=False, delay=0, with_stats=False):
        self.auth = auth; self.fail_request = fail_request; self.wrong_id = wrong_id
        self.requests = []; self.ready = Event(); self.port = None; self.error = None
        self.delay = delay
        self.with_stats = with_stats
        self.thread = Thread(target=self.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        assert self.ready.wait(5), 'fake OBS did not start'
        if self.error: raise self.error
        return self

    def __exit__(self, *_):
        self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(5)
        assert not self.thread.is_alive()

    def run(self):
        try: asyncio.run(self.main())
        except BaseException as exc: self.error = exc; self.ready.set()

    async def main(self):
        self.loop = asyncio.get_running_loop(); self.stop = asyncio.Event()
        async with serve(self.handler, '127.0.0.1', 0, max_size=262144, compression=None) as server:
            self.port = server.sockets[0].getsockname()[1]; self.ready.set()
            await self.stop.wait()

    async def handler(self, ws):
        hello = {'rpcVersion': 1, 'obsWebSocketVersion': '5.7.2'}
        if self.auth: hello['authentication'] = {'salt': 'fake-salt', 'challenge': 'fake-challenge'}
        try:
            if self.delay: await asyncio.sleep(self.delay)
            await ws.send(json.dumps({'op': 0, 'd': hello}))
            if not self.auth:
                await ws.wait_closed(); return
            identify = json.loads(await ws.recv())
            password_hash = base64.b64encode(sha256(b'test-passwordfake-salt').digest()).decode()
            expected = base64.b64encode(sha256((password_hash + 'fake-challenge').encode()).digest()).decode()
            if identify['d']['authentication'] != expected:
                await ws.close(code=4009, reason='untrusted error with a secret'); return
            assert identify == {'op': 1, 'd': {'rpcVersion': 1, 'authentication': expected, 'eventSubscriptions': 0}}
            await ws.send(json.dumps({'op': 2, 'd': {'negotiatedRpcVersion': 1}}))
            values = {
                'GetVersion': {'obsVersion': '33.0.1', 'obsWebSocketVersion': '5.7.2', 'availableRequests': ['GetStats'] if self.with_stats else []},
                'GetStreamStatus': {'outputActive': True, 'outputReconnecting': False, 'outputDuration': 1200,
                    'outputBytes': 98765, 'outputSkippedFrames': 1, 'outputTotalFrames': 30, 'streamKey': 'never-return-me'},
                'GetSceneList': {'currentProgramSceneName': 'Studio', 'scenes': [{'sceneName': 'Studio'}, {'sceneName': 'Zprávy'}]},
                'GetVideoSettings': {'outputWidth': 1920, 'outputHeight': 1080, 'fpsNumerator': 30000, 'fpsDenominator': 1001},
                'GetStats': {'activeFps': 29.97, 'averageFrameRenderTime': 4.5, 'renderSkippedFrames': 2,
                    'renderTotalFrames': 1500, 'outputSkippedFrames': 1, 'outputTotalFrames': 1499,
                    'private_data': 'must-not-leak'},
            }
            async for raw in ws:
                request = json.loads(raw); data = request['d']; name = data['requestType']
                self.requests.append(name)
                result = name != self.fail_request
                await ws.send(json.dumps({'op': 7, 'd': {'requestType': name, 'requestId': 'wrong' if self.wrong_id else data['requestId'],
                    'requestStatus': {'result': result, 'code': 100 if result else 500, 'comment': 'sensitive-server-info'},
                    'responseData': values.get(name, {})}}))
        except ConnectionClosed:
            pass


def test_local_authenticated_snapshot_is_strictly_read_only_and_filtered(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    caplog.set_level('DEBUG')
    # The synthetic server emits its own fabricated response at DEBUG; it is
    # not part of the application whose logs this assertion covers.
    monkeypatch.setattr(logging.getLogger('websockets.server'), 'disabled', True)
    with FakeObs() as obs:
        response = TestClient(app).post('/api/v1/obs/check', json={'port': obs.port, 'password': 'test-password'})
        assert response.status_code == 200
        result = response.json()
        assert result['port'] == obs.port and result['active'] is True and result['current_scene'] == 'Studio'
        assert result['scenes'] == ['Studio', 'Zprávy'] and result['output_bytes'] == 98765
        assert result['fps_numerator'] == 30000 and result['fps_denominator'] == 1001
        assert 'never-return-me' not in response.text and 'test-password' not in response.text
        assert response.headers['cache-control'] == 'no-store'
        assert obs.requests == ['GetVersion', 'GetStreamStatus', 'GetSceneList', 'GetVideoSettings']
    assert 'test-password' not in caplog.text and 'never-return-me' not in caplog.text
    assert not list(tmp_path.iterdir())


def test_obs_protocol_logger_stays_silent_after_global_logging_reconfiguration(tmp_path,monkeypatch,caplog):
    import subprocess,sys
    from newsrs import obs_status
    code = '''import logging.config
from newsrs import obs_status
logging.config.dictConfig({'version':1,'disable_existing_loggers':False})
assert obs_status._log.disabled and not obs_status._log.isEnabledFor(logging.DEBUG)
assert obs_status._log is not logging.getLogger('newsrs.obs.websocket.silent')
'''
    result=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=10)
    assert result.returncode==0,result.stderr
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));caplog.set_level('DEBUG')
    monkeypatch.setattr(logging.getLogger('websockets.server'),'disabled',True)
    registered=logging.getLogger('newsrs.obs.websocket.silent')
    monkeypatch.setattr(registered,'disabled',False)
    assert registered is not obs_status._log
    with FakeObs() as obs:
        response=TestClient(app).post('/api/v1/obs/check',json={'port':obs.port,'password':'test-password'})
        assert response.status_code==200
    assert 'test-password' not in caplog.text and 'never-return-me' not in caplog.text


def test_optional_render_stats_are_filtered_and_failure_preserves_stream_snapshot():
    with FakeObs(with_stats=True) as obs:
        response = TestClient(app).post('/api/v1/obs/check', json={'port':obs.port,'password':'test-password'})
        assert response.status_code == 200
        assert response.json()['render_stats'] == {'active_fps':29.97, 'average_render_ms':4.5,
            'render_skipped_frames':2, 'render_total_frames':1500, 'output_skipped_frames':1, 'output_total_frames':1499}
        assert obs.requests[-1] == 'GetStats' and 'must-not-leak' not in response.text
    with FakeObs(with_stats=True, fail_request='GetStats') as obs:
        response = TestClient(app).post('/api/v1/obs/check', json={'port':obs.port,'password':'test-password'})
        assert response.status_code == 200 and response.json()['active'] is True and response.json()['render_stats'] is None
    with FakeObs() as obs:
        response = TestClient(app).post('/api/v1/obs/check', json={'port':obs.port,'password':'test-password'})
        assert response.status_code == 200 and response.json()['render_stats'] is None
        assert 'GetStats' not in obs.requests


@pytest.mark.parametrize('key,value', [('activeFps',float('nan')), ('activeFps',True), ('activeFps',1001),
    ('averageFrameRenderTime',-1), ('renderSkippedFrames',-1), ('outputTotalFrames',2**53), ('renderTotalFrames',1.5)])
def test_render_stats_reject_invalid_and_unsafe_values(key,value):
    values={'activeFps':30, 'averageFrameRenderTime':2, 'renderSkippedFrames':0, 'renderTotalFrames':100,
            'outputSkippedFrames':0, 'outputTotalFrames':100}
    assert _render_stats({**values,key:value}) is None


def test_no_auth_and_incorrect_password_stop_before_any_obs_request():
    with FakeObs(auth=False) as obs:
        response = TestClient(app).post('/api/v1/obs/check', json={'port': obs.port, 'password': 'test-password'})
        assert response.status_code == 409 and response.headers['x-newsrs-obs-error'] == 'authentication_required' and obs.requests == []
    with FakeObs() as obs:
        response = TestClient(app).post('/api/v1/obs/check', json={'port': obs.port, 'password': 'wrong'})
        assert response.status_code == 502 and response.headers['x-newsrs-obs-error'] == 'authentication' and 'wrong' not in response.text
        assert 'untrusted error' not in response.text and obs.requests == []


def test_bad_response_is_sanitized_and_no_partial_status_is_returned():
    for kwargs in ({'fail_request': 'GetSceneList'}, {'wrong_id': True}):
        with FakeObs(**kwargs) as obs:
            response = TestClient(app).post('/api/v1/obs/check', json={'port': obs.port, 'password': 'test-password'})
            assert response.status_code == 502
            assert 'sensitive-server-info' not in response.text and 'never-return-me' not in response.text
            assert 'active' not in response.json()


def test_invalid_fields_and_cross_origin_do_not_open_connection():
    client = TestClient(app)
    for payload in ({'port': 0, 'password': 'test-password'}, {'port': 4455, 'password': ''},
                    {'port': 4455, 'password': 'top-secret', 'host': 'example.com'},
                    {'port': 4455, 'password': 'x', 'command': 'StartStream'}):
        response = client.post('/api/v1/obs/check', json=payload)
        assert response.status_code == 422 and 'top-secret' not in response.text
    assert client.post('/api/v1/obs/check', json={'port': 4455, 'password': 'fake'}, headers={'Origin': 'https://untrusted.example'}).status_code == 403


def test_limits_and_actual_errors_do_not_return_stale_values():
    version = {'obsVersion': '33', 'obsWebSocketVersion': '5'}
    status = {'outputActive': False, 'outputReconnecting': False, 'outputDuration': 0, 'outputBytes': 0, 'outputSkippedFrames': 0, 'outputTotalFrames': 0}
    video = {'outputWidth': 1920, 'outputHeight': 1080, 'fpsNumerator': 30, 'fpsDenominator': 1}
    result = _summarize(version, status, {'currentProgramSceneName': 'Scene', 'scenes': [{'sceneName': str(i)} for i in range(201)]}, video)
    assert len(result['scenes']) == 200 and result['scenes_truncated']
    with pytest.raises(ObsProblem): _summarize(version, {**status, 'outputActive': 'false'}, {'scenes': []}, video)
    with pytest.raises(ObsProblem): _summarize(version, status, {'scenes': []}, {**video, 'fpsDenominator': 0})
    with pytest.raises(ObsProblem): asyncio.run(get_snapshot(0, 'test'))


def test_slow_local_server_times_out_without_retry(monkeypatch):
    monkeypatch.setattr('newsrs.obs_status.SNAPSHOT_TIMEOUT', 0.05)
    with FakeObs(delay=0.2) as obs:
        response = TestClient(app).post('/api/v1/obs/check', json={'port': obs.port, 'password': 'test-password'})
        assert response.status_code == 502 and 'časovém limitu' in response.json()['detail']
        assert obs.requests == []


def test_impossible_frame_counts_are_not_reported():
    version={'obsVersion':'33','obsWebSocketVersion':'5'}
    status={'outputActive':True,'outputReconnecting':False,'outputDuration':10,'outputBytes':100,'outputSkippedFrames':2,'outputTotalFrames':1}
    scenes={'currentProgramSceneName':'Studio','scenes':[{'sceneName':'Studio'}]}
    video={'outputWidth':1920,'outputHeight':1080,'fpsNumerator':30,'fpsDenominator':1}
    with pytest.raises(ObsProblem) as error:_summarize(version,status,scenes,video)
    assert error.value.code=='invalid_response'
    stats={'activeFps':30,'averageFrameRenderTime':2,'renderSkippedFrames':2,'renderTotalFrames':1,'outputSkippedFrames':0,'outputTotalFrames':1}
    assert _render_stats(stats) is None
    assert _render_stats({**stats,'renderSkippedFrames':1,'outputSkippedFrames':2}) is None
