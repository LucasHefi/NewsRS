"""Immutable receipts link imported copies to the untrusted source archive."""
STATEMENTS=(
    '''CREATE TABLE creation_set_imports (
        id TEXT PRIMARY KEY,
        archive_sha256 TEXT NOT NULL CHECK(length(archive_sha256)=64),
        archive_json TEXT NOT NULL CHECK(length(archive_json)<=262144),
        prompt_revision_id TEXT NOT NULL UNIQUE REFERENCES prompt_revisions(id) ON DELETE RESTRICT,
        style_revision_id TEXT NOT NULL UNIQUE REFERENCES music_style_revisions(id) ON DELETE RESTRICT,
        set_revision_id TEXT NOT NULL UNIQUE REFERENCES creation_set_revisions(id) ON DELETE RESTRICT,
        created_at TEXT NOT NULL
    )''',
    '''CREATE TRIGGER creation_set_imports_no_update BEFORE UPDATE ON creation_set_imports
        BEGIN SELECT RAISE(ABORT, 'creation set import receipts are immutable'); END''',
    '''CREATE TRIGGER creation_set_imports_no_delete BEFORE DELETE ON creation_set_imports
        BEGIN SELECT RAISE(ABORT, 'creation set import receipts are immutable'); END''',
)
