"""Provenance and request identity for lyric revisions written by an agent."""

STATEMENTS = (
    '''CREATE TABLE lyric_agent_revisions (
        revision_id VARCHAR(36) NOT NULL PRIMARY KEY,
        operation VARCHAR(6) NOT NULL CHECK (operation IN ('create', 'edit')),
        request_key VARCHAR(36),
        request_sha256 VARCHAR(64),
        CONSTRAINT uq_lyric_agent_revisions_request_key UNIQUE (request_key),
        CHECK ((operation='create' AND request_key IS NOT NULL AND request_sha256 IS NOT NULL)
            OR (operation='edit' AND request_key IS NULL AND request_sha256 IS NULL)),
        FOREIGN KEY (revision_id) REFERENCES lyric_revisions(id) ON DELETE RESTRICT
    )''',
)
