"""Shared DDL for durable, unfinished VST3 publications."""

STATEMENT = '''CREATE TABLE vst3_publications (
    request_id VARCHAR(36) NOT NULL PRIMARY KEY,
    artifact_id VARCHAR(36) NOT NULL,
    source_artifact_id VARCHAR(36) NOT NULL,
    source_decision_sequence INTEGER NOT NULL CHECK (source_decision_sequence > 0),
    source_sha256 VARCHAR(64) NOT NULL CHECK (length(source_sha256) = 64 AND source_sha256 NOT GLOB '*[^0-9a-f]*'),
    snapshot_signature VARCHAR(64) NOT NULL CHECK (length(snapshot_signature) = 64 AND snapshot_signature NOT GLOB '*[^0-9a-f]*'),
    class_id VARCHAR(32) NOT NULL CHECK (length(class_id) = 32 AND class_id NOT GLOB '*[^0-9A-F]*'),
    clipped_samples INTEGER NOT NULL CHECK (clipped_samples >= 0),
    latency_samples INTEGER NOT NULL CHECK (latency_samples BETWEEN 0 AND 480000),
    output_sha256 VARCHAR(64) NOT NULL CHECK (length(output_sha256) = 64 AND output_sha256 NOT GLOB '*[^0-9a-f]*'),
    size_bytes INTEGER NOT NULL CHECK (size_bytes BETWEEN 1 AND 116248576),
    frames INTEGER NOT NULL CHECK (frames BETWEEN 1 AND 28800000),
    created_at VARCHAR(32) NOT NULL,
    UNIQUE (artifact_id),
    CHECK (artifact_id != source_artifact_id),
    FOREIGN KEY (source_artifact_id) REFERENCES music_artifacts(id) ON DELETE RESTRICT
)'''
