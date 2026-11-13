"""Durable receipts for resumable agent backup uploads."""
STATEMENTS=(
    """CREATE TABLE agent_backup_uploads (
        id TEXT PRIMARY KEY, size_bytes INTEGER NOT NULL CHECK(size_bytes BETWEEN 1 AND 107374182400),
        sha256 TEXT NOT NULL CHECK(length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
        stage_dev INTEGER NOT NULL CHECK(stage_dev>=0), stage_ino INTEGER NOT NULL CHECK(stage_ino>0),
        received_bytes INTEGER NOT NULL CHECK(received_bytes BETWEEN 0 AND size_bytes),
        status TEXT NOT NULL CHECK(status IN ('receiving','publishing','completed','cancelling','cancelled','uncertain','expired')),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        CHECK(status NOT IN ('publishing','completed') OR received_bytes=size_bytes)
    )""",
    'CREATE INDEX ix_agent_backup_upload_status ON agent_backup_uploads(status,created_at,id)',
)
