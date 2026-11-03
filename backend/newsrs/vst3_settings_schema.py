"""Schema shared by the migration and verified backup restore."""

MAX_SETTINGS = 1000
MAX_PER_EFFECT = 100


def clean_name(value: str) -> str:
    value = value.strip()
    if (not value or len(value) > 120 or len(value.casefold()) > 360
            or any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value)):
        raise ValueError('Zadejte platný název nastavení.')
    return value


STATEMENTS = (
    '''CREATE TABLE vst3_parameter_settings (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        name VARCHAR(120) NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
        name_key VARCHAR(360) NOT NULL CHECK (length(name_key) BETWEEN 1 AND 360),
        snapshot_signature VARCHAR(64) NOT NULL CHECK (length(snapshot_signature)=64 AND snapshot_signature NOT GLOB '*[^0-9a-f]*'),
        class_id VARCHAR(32) NOT NULL CHECK (length(class_id)=32 AND class_id NOT GLOB '*[^0-9A-F]*'),
        parameters_json TEXT NOT NULL CHECK (length(parameters_json) <= 8192),
        tail_seconds INTEGER NOT NULL CHECK (tail_seconds BETWEEN 0 AND 10),
        created_at VARCHAR(32) NOT NULL CHECK (length(created_at) BETWEEN 20 AND 32),
        UNIQUE (snapshot_signature, class_id, name_key)
    )''',
)
