"""Durable, revision-fenced user review of agent-proposed track decisions."""
STATEMENTS = (
    '''CREATE TABLE agent_review_policy (
        id INTEGER NOT NULL PRIMARY KEY CHECK(id=1),
        revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
        track_decisions TEXT NOT NULL CHECK(track_decisions IN ('direct','review'))
    )''',
    '''CREATE TABLE agent_track_reviews (
        id VARCHAR(36) NOT NULL PRIMARY KEY,
        artifact_id VARCHAR(36) NOT NULL REFERENCES music_artifacts(id) ON DELETE RESTRICT,
        decision TEXT NOT NULL CHECK(decision IN ('approved','rejected','draft')),
        expected_sequence INTEGER NOT NULL CHECK(expected_sequence BETWEEN 0 AND 1000000),
        expected_sha256 VARCHAR(64) NOT NULL CHECK(length(expected_sha256)=64),
        policy_revision INTEGER NOT NULL CHECK(policy_revision BETWEEN 1 AND 2147483647),
        status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
        result_sequence INTEGER,
        playlist_result TEXT CHECK(playlist_result IS NULL OR playlist_result IN ('not_applicable','disabled','already_approved','already_present','full','added')),
        created_at VARCHAR(32) NOT NULL,
        resolved_at VARCHAR(32),
        CHECK((status='pending' AND result_sequence IS NULL AND playlist_result IS NULL AND resolved_at IS NULL) OR
              (status='rejected' AND result_sequence IS NULL AND playlist_result IS NULL AND resolved_at IS NOT NULL) OR
              (status='accepted' AND result_sequence=expected_sequence+1 AND playlist_result IS NOT NULL AND resolved_at IS NOT NULL))
    )''',
    'CREATE INDEX ix_agent_track_reviews_status ON agent_track_reviews(status, created_at, id)',
)
