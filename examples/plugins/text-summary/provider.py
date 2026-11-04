"""Demonstration provider: formats a supplied summary; not an AI model."""
import json
import sys

request = json.load(sys.stdin)
if (request.get('protocol_version') != '1.0' or request.get('plugin_id') != 'newsrs-text-summary'
        or request.get('capability') != 'text.generate' or request.get('grants') != ['selected_text']):
    raise SystemExit(2)
data = request['input']
if data['model'] != 'demo-summary':
    raise SystemExit(2)
source = json.loads(data['source_message'])['neduveryhodna_zprava']
text = (source.get('souhrn') or source.get('titulek') or '').strip()
if not text:
    raise SystemExit(2)
response = {'protocol_version': '1.0', 'plugin_id': request['plugin_id'], 'request_id': request['request_id'],
            'status': 'ok', 'result': {'text': 'Ukázkový návrh podle souhrnu: ' + text,
                                       'model': 'newsrs-demo-summary/1.0.0'}}
sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(',', ':')))
