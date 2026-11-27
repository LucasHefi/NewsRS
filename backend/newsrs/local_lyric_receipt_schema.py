"""App-owned idempotency records for manual lyric mutations."""

STATEMENTS = (
    """CREATE TABLE local_lyric_receipts (
        request_id TEXT PRIMARY KEY NOT NULL,
        operation TEXT NOT NULL CHECK (operation IN ('create', 'edit', 'approve')),
        request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
        document_id TEXT NOT NULL REFERENCES lyric_documents(id),
        expected_revision_id TEXT REFERENCES lyric_revisions(id),
        result_revision_id TEXT NOT NULL REFERENCES lyric_revisions(id),
        CHECK ((operation = 'create') = (expected_revision_id IS NULL))
    )""",
)
