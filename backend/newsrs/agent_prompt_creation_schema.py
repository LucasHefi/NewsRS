"""Immutable receipts for recoverable agent prompt creation."""
STATEMENTS=(
    '''CREATE TABLE agent_prompt_creations (
        prompt_id TEXT PRIMARY KEY REFERENCES prompt_templates(id) ON DELETE RESTRICT,
        revision_id TEXT NOT NULL UNIQUE REFERENCES prompt_revisions(id) ON DELETE RESTRICT,
        original_name TEXT NOT NULL,
        created_at TEXT NOT NULL
    )''',
    '''CREATE TRIGGER agent_prompt_creations_no_update BEFORE UPDATE ON agent_prompt_creations
       BEGIN SELECT RAISE(ABORT, 'agent prompt creation receipts are immutable'); END''',
    '''CREATE TRIGGER agent_prompt_creations_no_delete BEFORE DELETE ON agent_prompt_creations
       BEGIN SELECT RAISE(ABORT, 'agent prompt creation receipts are immutable'); END''',
)
