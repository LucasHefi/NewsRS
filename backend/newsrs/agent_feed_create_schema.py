"""Durable receipts for agent-created sources, retained even if deleted."""
STATEMENTS = (
    '''CREATE TABLE agent_feed_creations (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 300),
        url TEXT NOT NULL CHECK(length(url) BETWEEN 1 AND 2048),
        created_at TEXT NOT NULL
    )''',
)
