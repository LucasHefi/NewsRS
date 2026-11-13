"""Immutable receipts for version-fenced agent style and set edits."""
STATEMENTS=(
    '''CREATE TABLE agent_style_edit_receipts (
        request_id TEXT PRIMARY KEY,
        entity_id TEXT NOT NULL REFERENCES music_styles(id) ON DELETE RESTRICT,
        expected_revision_id TEXT NOT NULL REFERENCES music_style_revisions(id) ON DELETE RESTRICT,
        result_revision_id TEXT NOT NULL REFERENCES music_style_revisions(id) ON DELETE RESTRICT,
        changed INTEGER NOT NULL CHECK(changed IN (0,1)),
        created_at TEXT NOT NULL,
        CHECK((changed=0 AND expected_revision_id=result_revision_id) OR (changed=1 AND expected_revision_id<>result_revision_id))
    )''',
    '''CREATE TABLE agent_set_edit_receipts (
        request_id TEXT PRIMARY KEY,
        entity_id TEXT NOT NULL REFERENCES creation_sets(id) ON DELETE RESTRICT,
        expected_revision_id TEXT NOT NULL REFERENCES creation_set_revisions(id) ON DELETE RESTRICT,
        result_revision_id TEXT NOT NULL REFERENCES creation_set_revisions(id) ON DELETE RESTRICT,
        changed INTEGER NOT NULL CHECK(changed IN (0,1)),
        created_at TEXT NOT NULL,
        CHECK((changed=0 AND expected_revision_id=result_revision_id) OR (changed=1 AND expected_revision_id<>result_revision_id))
    )''',
)

PROMPT_STATEMENTS=(
    '''CREATE TABLE agent_prompt_edit_receipts (
        request_id TEXT PRIMARY KEY,
        entity_id TEXT NOT NULL REFERENCES prompt_templates(id) ON DELETE RESTRICT,
        expected_revision_id TEXT NOT NULL REFERENCES prompt_revisions(id) ON DELETE RESTRICT,
        result_revision_id TEXT NOT NULL REFERENCES prompt_revisions(id) ON DELETE RESTRICT,
        changed INTEGER NOT NULL CHECK(changed IN (0,1)),
        created_at TEXT NOT NULL,
        CHECK((changed=0 AND expected_revision_id=result_revision_id) OR (changed=1 AND expected_revision_id<>result_revision_id))
    )''',
)
