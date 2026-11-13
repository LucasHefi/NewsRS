"""Immutable receipts for recoverable agent library creations."""
STATEMENTS = (
    '''CREATE TABLE agent_library_creations (
        kind TEXT NOT NULL CHECK(kind IN ('style','set')),
        id TEXT NOT NULL,
        operation TEXT NOT NULL CHECK(operation IN ('create','duplicate')),
        source_id TEXT,
        request_json TEXT NOT NULL CHECK(length(request_json) <= 8192),
        revision_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(kind,id),
        CHECK((operation='create' AND source_id IS NULL) OR (operation='duplicate' AND source_id IS NOT NULL))
    )''',
    '''CREATE TRIGGER agent_library_creations_no_update BEFORE UPDATE ON agent_library_creations
       BEGIN SELECT RAISE(ABORT, 'agent library creation receipts are immutable'); END''',
    '''CREATE TRIGGER agent_library_creations_no_delete BEFORE DELETE ON agent_library_creations
       BEGIN SELECT RAISE(ABORT, 'agent library creation receipts are immutable'); END''',
)
