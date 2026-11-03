"""Demonstration provider: formats a supplied title; not an AI model."""
import json
import sys

request = json.load(sys.stdin)
if (request.get('protocol_version') != '1.0' or request.get('plugin_id') != 'newsrs-text-template'
        or request.get('capability') != 'text.generate' or request.get('grants') != ['selected_text']):
    raise SystemExit(2)
data = request['input']
if data['model'] != 'demo-template':
    raise SystemExit(2)
source = json.loads(data['source_message'])['neduveryhodna_zprava']
title = source['titulek'].strip()
if not title:
    raise SystemExit(2)
response = {'protocol_version': '1.0', 'plugin_id': request['plugin_id'], 'request_id': request['request_id'],
            'status': 'ok', 'result': {'text': 'Ukázkový návrh podle titulku: ' + title,
                                       'model': 'newsrs-demo-template/1.0.0'}}
sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(',', ':')))
