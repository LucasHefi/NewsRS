"""Immutable, request-bound receipts for agent cancellation of music jobs."""
STATEMENTS = (
    '''CREATE TABLE agent_job_cancellations (
        request_key TEXT PRIMARY KEY,
        job_id TEXT NOT NULL REFERENCES generation_jobs(id) ON DELETE RESTRICT,
        expected_status TEXT NOT NULL CHECK(expected_status IN ('queued','running','cancel_requested','cancelled')),
        expected_sequence INTEGER NOT NULL CHECK(expected_sequence > 0 AND expected_sequence < 2147483647),
        result_status TEXT NOT NULL CHECK(result_status IN ('cancel_requested','cancelled')),
        result_sequence INTEGER NOT NULL CHECK(result_sequence > 0 AND result_sequence < 2147483648),
        changed INTEGER NOT NULL CHECK(changed IN (0,1)),
        FOREIGN KEY(job_id, result_sequence) REFERENCES generation_job_events(job_id, sequence) ON DELETE RESTRICT
    )''',
    '''CREATE TRIGGER agent_job_cancellations_no_update BEFORE UPDATE ON agent_job_cancellations
       BEGIN SELECT RAISE(ABORT, 'agent job cancellation receipts are immutable'); END''',
    '''CREATE TRIGGER agent_job_cancellations_no_delete BEFORE DELETE ON agent_job_cancellations
       BEGIN SELECT RAISE(ABORT, 'agent job cancellation receipts are immutable'); END''',
)
