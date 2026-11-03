"""Synthetic packaged visual-bridge check shared by local package probes."""
import json
from urllib.request import Request


def start_visual_probe(opener, origin):
    def post(path, payload):
        request = Request(origin + path, data=json.dumps(payload).encode('utf-8'), method='POST',
                          headers={'Content-Type': 'application/json', 'Origin': origin})
        with opener.open(request, timeout=20) as response:
            return response.status, json.load(response)
    code, scene = post('/api/v1/visual/scenes', {'name':'Syntetická scéna', 'text_layers': [{'content': 'Syntetický titulek'}]})
    if code != 201:
        raise RuntimeError('Synthetic visual scene could not be created')
    code, started = post('/api/v1/obs/visual-bridge/start',
                         {'scene_id':scene['id'], 'allow_local_clients':True, 'allow_current':True})
    if code != 200 or started.get('status') != 'running' or started.get('scene_id') != scene['id'] or started.get('allow_current') is not True:
        raise RuntimeError('Packaged visual bridge did not start')
    port = started['port']
    base = f'http://127.0.0.1:{port}'
    with opener.open(base + '/?newsrs_visual_scene=' + scene['id'] + '&now_playing=1', timeout=10) as response:
        if response.status != 200 or b'<html' not in response.read().lower():
            raise RuntimeError('Packaged visual output unavailable')
    with opener.open(base + '/api/v1/visual/scenes/' + scene['id'], timeout=10) as response:
        layers = json.load(response).get('text_layers')
        if not isinstance(layers, list) or len(layers) != 1 or layers[0].get('content') != 'Syntetický titulek':
            raise RuntimeError('Text layer is missing from the packaged visual bridge')
    with opener.open(base + '/api/v1/playback/lease/current', timeout=10) as response:
        if json.load(response) != {'reported':None}:
            raise RuntimeError('Unexpected synthetic playback report')
    return port
