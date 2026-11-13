"""User-controlled agent lyric approvals and recoverable receipts."""
STATEMENTS = (
    '''CREATE TABLE agent_lyric_review_policy (
        id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_lyric_review_requests (
        id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES lyric_documents(id) ON DELETE RESTRICT,
        expected_revision_id TEXT NOT NULL REFERENCES lyric_revisions(id) ON DELETE RESTRICT,
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 1 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        result_revision_id TEXT REFERENCES lyric_revisions(id) ON DELETE RESTRICT,
        changed INTEGER CHECK(changed IN (0,1)), created_at TEXT NOT NULL, resolved_at TEXT,
        CHECK((status='pending' AND result_revision_id IS NULL AND changed IS NULL AND resolved_at IS NULL) OR
              (status='rejected' AND result_revision_id IS NULL AND changed IS NULL AND resolved_at IS NOT NULL) OR
              (status='accepted' AND result_revision_id IS NOT NULL AND changed IS NOT NULL AND resolved_at IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_lyric_review_requests_status ON agent_lyric_review_requests(status,created_at,id)',
    'CREATE INDEX ix_agent_lyric_review_requests_result ON agent_lyric_review_requests(result_revision_id)',
)
