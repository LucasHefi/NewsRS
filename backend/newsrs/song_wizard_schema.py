"""Durable checkpoints for the local song wizard."""
STATEMENT = """CREATE TABLE song_wizard_runs (
    request_id TEXT PRIMARY KEY NOT NULL,
    settings TEXT NOT NULL,
    title TEXT NOT NULL,
    preset_name TEXT NOT NULL,
    selection_id TEXT NOT NULL REFERENCES article_decisions(id),
    mode TEXT NOT NULL CHECK(mode IN ('manual','direct')),
    stage TEXT NOT NULL CHECK(stage IN ('lyrics','lyric_review','music','music_review','queued')),
    lyric_document_id TEXT REFERENCES lyric_documents(id),
    lyric_revision_id TEXT REFERENCES lyric_revisions(id),
    job_id TEXT REFERENCES generation_jobs(id),
    artifact_id TEXT REFERENCES music_artifacts(id),
    entry_id TEXT,
    attempt INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    claim TEXT,
    available_at REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
)"""
