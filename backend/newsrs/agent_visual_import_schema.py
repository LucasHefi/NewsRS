"""Durable identifiers and committed offsets for agent visual uploads."""
STATEMENTS = (
    '''CREATE TABLE agent_visual_imports (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),
        size_bytes INTEGER NOT NULL CHECK(size_bytes BETWEEN 1 AND 1073741824),
        sha256 TEXT NOT NULL CHECK(length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
        received_bytes INTEGER NOT NULL CHECK(received_bytes BETWEEN 0 AND size_bytes),
        status TEXT NOT NULL CHECK(status IN ('receiving','completed','cancelled','expired')),
        media_type TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK((status='completed' AND received_bytes=size_bytes AND media_type IN
            ('image/png','image/jpeg','image/webp','video/mp4','video/webm')) OR
            (status!='completed' AND media_type IS NULL))
    )''',
    'CREATE INDEX ix_agent_visual_import_status ON agent_visual_imports(status,created_at,id)',
)
