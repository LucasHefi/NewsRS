"""Persistent request identities for stream profile revisions."""
STATEMENTS = (
    '''CREATE TABLE agent_stream_edit_receipts (
        request_id TEXT PRIMARY KEY,
        profile_id TEXT NOT NULL,
        expected_revision INTEGER NOT NULL CHECK(expected_revision >= 1),
        result_revision INTEGER NOT NULL CHECK(result_revision = expected_revision + 1),
        FOREIGN KEY(profile_id, expected_revision) REFERENCES stream_profile_revisions(profile_id, sequence) ON DELETE RESTRICT,
        FOREIGN KEY(profile_id, result_revision) REFERENCES stream_profile_revisions(profile_id, sequence) ON DELETE RESTRICT
    )''',
)
