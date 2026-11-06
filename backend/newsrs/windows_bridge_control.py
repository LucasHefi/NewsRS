"""Strict private control messages for a supervised Windows bridge."""
import json
import re


def parse_control(raw):
    if not isinstance(raw, bytes) or not raw.endswith(b'\n') or len(raw) > 1024:
        raise ValueError('Invalid control message')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ValueError('Duplicate control field')
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('Invalid control message') from None
    if value in ({'op':'snapshot'}, {'op':'effect'}, {'op':'effect-control'}): return value
    if (isinstance(value, dict) and set(value) == {'op', 'playback_id'} and value['op'] == 'skip'
            and isinstance(value['playback_id'], str) and re.fullmatch(r'[0-9a-f]{32}', value['playback_id'], re.ASCII)):
        return value
    if (isinstance(value, dict) and set(value) == {'op', 'session_id', 'bypassed'}
            and value['op'] == 'effect-bypass' and isinstance(value['session_id'], str)
            and re.fullmatch(r'[0-9a-f]{32}', value['session_id'], re.ASCII)
            and type(value['bypassed']) is bool):
        return value
    raise ValueError('Unsupported control operation')


def dispatch(server, message):
    if message['op'] == 'snapshot': return server.control_snapshot()
    if message['op'] == 'effect': return server.effect_snapshot()
    if message['op'] == 'effect-control': return server.effect_control_snapshot()
    if message['op'] == 'effect-bypass': return server.request_effect_bypass(message['session_id'], message['bypassed'])
    return server.request_skip(message['playback_id'])
