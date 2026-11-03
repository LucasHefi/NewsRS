"""Bounded, canonical parameter values carried into VST3 provenance."""
import json
import math


def normalize_parameters(parameters):
    if not isinstance(parameters, list) or len(parameters) > 128:
        raise ValueError('Neplatný seznam parametrů efektu.')
    found = []; seen = set()
    for item in parameters:
        if not isinstance(item, dict) or set(item) != {'id', 'value'}:
            raise ValueError('Neplatný parametr efektu.')
        identifier, level = item['id'], item['value']
        if (type(identifier) is not int or not 0 <= identifier <= 0xffffffff or identifier in seen
                or type(level) not in (int, float) or not math.isfinite(level) or not 0 <= level <= 1):
            raise ValueError('Neplatná hodnota parametru efektu.')
        seen.add(identifier); found.append({'id': identifier, 'value': float(level)})
    return sorted(found, key=lambda item: item['id'])


def encode_parameters(parameters):
    value = json.dumps(normalize_parameters(parameters), sort_keys=True, separators=(',', ':'), allow_nan=False)
    if len(value) > 8192: raise ValueError('Seznam parametrů je příliš dlouhý.')
    return value


def decode_parameters(value):
    if not isinstance(value, str) or len(value) > 8192: raise ValueError('Neplatný záznam parametrů.')
    try: parameters = json.loads(value)
    except (ValueError, RecursionError): raise ValueError('Neplatný záznam parametrů.') from None
    if encode_parameters(parameters) != value: raise ValueError('Neplatný záznam parametrů.')
    return normalize_parameters(parameters)
