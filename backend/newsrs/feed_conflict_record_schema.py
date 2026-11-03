"""Durable observations and explicit skip decisions for ambiguous feed items."""
STATEMENTS = (
    '''ALTER TABLE feeds ADD COLUMN last_refresh_batch VARCHAR(32)''',
    '''CREATE TABLE feed_conflict_records (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        feed_id VARCHAR(36) NOT NULL,
        fingerprint VARCHAR(64) NOT NULL,
        snapshot TEXT NOT NULL CHECK (length(snapshot) <= 65536),
        first_seen VARCHAR(32) NOT NULL,
        last_seen VARCHAR(32) NOT NULL,
        ignored_at VARCHAR(32),
        UNIQUE (feed_id, fingerprint),
        FOREIGN KEY (feed_id) REFERENCES feeds(id) ON DELETE RESTRICT
    )''',
    '''CREATE INDEX ix_feed_conflict_records_pending
       ON feed_conflict_records (feed_id, ignored_at, last_seen)''',
    '''CREATE TABLE feed_conflict_decisions (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        conflict_id VARCHAR(36) NOT NULL,
        action VARCHAR(8) NOT NULL CHECK (action IN ('skip','reopen')),
        created_at VARCHAR(32) NOT NULL,
        FOREIGN KEY (conflict_id) REFERENCES feed_conflict_records(id) ON DELETE RESTRICT
    )''',
    '''CREATE TRIGGER feed_conflict_records_no_evidence_update
       BEFORE UPDATE OF id,feed_id,fingerprint,snapshot,first_seen ON feed_conflict_records
       BEGIN SELECT RAISE(ABORT, 'feed conflict evidence is immutable'); END''',
    '''CREATE TRIGGER feed_conflict_records_no_delete BEFORE DELETE ON feed_conflict_records
       BEGIN SELECT RAISE(ABORT, 'feed conflict evidence is immutable'); END''',
    '''CREATE TRIGGER feed_conflict_decisions_no_update BEFORE UPDATE ON feed_conflict_decisions
       BEGIN SELECT RAISE(ABORT, 'feed conflict decisions are immutable'); END''',
    '''CREATE TRIGGER feed_conflict_decisions_no_delete BEFORE DELETE ON feed_conflict_decisions
       BEGIN SELECT RAISE(ABORT, 'feed conflict decisions are immutable'); END''',
)
