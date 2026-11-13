"""Durable, atomic receipts for agent prompt imports."""
STATEMENTS=(
    '''CREATE TABLE agent_prompt_imports (
        id TEXT PRIMARY KEY, bundle_sha256 TEXT NOT NULL CHECK(length(bundle_sha256)=64),
        prompt_ids_json TEXT NOT NULL CHECK(length(prompt_ids_json)<=8192),
        revision_counts_json TEXT NOT NULL CHECK(length(revision_counts_json)<=8192),
        total_revisions INTEGER NOT NULL CHECK(total_revisions BETWEEN 0 AND 1000),
        created_at TEXT NOT NULL
    )''',
)
