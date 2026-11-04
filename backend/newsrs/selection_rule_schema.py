"""Schema and canonical rule validation shared by API and backup restore."""
import json

MAX_TERMS = 10
MAX_TERM_LENGTH = 80
MAX_AGE_HOURS = 720
MAX_REVISION = 2**31 - 1


def clean_terms(values):
    if not isinstance(values, list) or len(values) > MAX_TERMS:
        raise ValueError('Zadejte nejvýše deset výrazů.')
    result = []
    seen = set()
    for value in values:
        if not isinstance(value, str):
            raise ValueError('Výraz musí být text.')
        value = value.strip()
        if (not value or len(value) > MAX_TERM_LENGTH or any(ord(ch) < 32 or ord(ch) == 127
                or 0xD800 <= ord(ch) <= 0xDFFF for ch in value)):
            raise ValueError('Výraz obsahuje nepovolené znaky nebo je příliš dlouhý.')
        key = value.casefold()
        if key in seen:
            raise ValueError('Stejný výraz nelze zadat vícekrát.')
        seen.add(key); result.append(value)
    return result


def encode_terms(values):
    return json.dumps(clean_terms(values), ensure_ascii=False, separators=(',', ':'))


def decode_terms(raw):
    if not isinstance(raw, str) or len(raw) > 8192:
        raise ValueError('Neplatné výrazy pravidla.')
    values = json.loads(raw)
    cleaned = clean_terms(values)
    if cleaned != values or encode_terms(values) != raw:
        raise ValueError('Neplatné výrazy pravidla.')
    return cleaned


STATEMENTS = (
    '''CREATE TABLE feed_selection_rules (
        feed_id VARCHAR(36) NOT NULL PRIMARY KEY,
        enabled BOOLEAN NOT NULL CHECK (enabled IN (0,1)),
        terms_json TEXT NOT NULL CHECK (length(terms_json) <= 8192),
        max_age_hours INTEGER CHECK (max_age_hours IS NULL OR max_age_hours BETWEEN 1 AND 720),
        revision INTEGER NOT NULL CHECK (revision BETWEEN 1 AND 2147483647),
        updated_at VARCHAR(32) NOT NULL CHECK (length(updated_at) BETWEEN 20 AND 32),
        FOREIGN KEY (feed_id) REFERENCES feeds(id) ON DELETE CASCADE
    )''',
    '''CREATE TABLE article_auto_selections (
        decision_id VARCHAR(36) NOT NULL PRIMARY KEY,
        rule_revision INTEGER NOT NULL CHECK (rule_revision BETWEEN 1 AND 2147483647),
        terms_json TEXT NOT NULL CHECK (length(terms_json) <= 8192),
        max_age_hours INTEGER CHECK (max_age_hours IS NULL OR max_age_hours BETWEEN 1 AND 720),
        matched_term VARCHAR(80) CHECK (matched_term IS NULL OR length(matched_term) BETWEEN 1 AND 80),
        FOREIGN KEY (decision_id) REFERENCES article_decisions(id) ON DELETE RESTRICT
    )''',
)
