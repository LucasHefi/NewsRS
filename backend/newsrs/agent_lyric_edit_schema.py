"""Durable idempotency receipts for agent lyric revisions."""
STATEMENTS = (
    '''CREATE TABLE agent_lyric_edit_receipts (
        request_id TEXT PRIMARY KEY,
        document_id TEXT NOT NULL REFERENCES lyric_documents(id) ON DELETE RESTRICT,
        expected_revision_id TEXT NOT NULL REFERENCES lyric_revisions(id) ON DELETE RESTRICT,
        result_revision_id TEXT NOT NULL REFERENCES lyric_revisions(id) ON DELETE RESTRICT,
        title TEXT NOT NULL, body TEXT NOT NULL,
        result_status TEXT NOT NULL CHECK(result_status IN ('draft', 'approved')),
        changed INTEGER NOT NULL CHECK(changed IN (0, 1)),
        created_at TEXT NOT NULL,
        CHECK((changed=0 AND expected_revision_id=result_revision_id) OR
              (changed=1 AND expected_revision_id<>result_revision_id AND result_status='draft'))
    )''',
)
