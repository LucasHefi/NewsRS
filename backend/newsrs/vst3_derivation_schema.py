"""Shared migration and restore DDL for rendered VST3 derivatives."""

STATEMENT = '''CREATE TABLE vst3_derivations (
    artifact_id VARCHAR(36) NOT NULL PRIMARY KEY,
    request_id VARCHAR(36) NOT NULL,
    source_artifact_id VARCHAR(36) NOT NULL,
    source_decision_sequence INTEGER NOT NULL CHECK (source_decision_sequence > 0),
    source_sha256 VARCHAR(64) NOT NULL CHECK (length(source_sha256) = 64 AND source_sha256 NOT GLOB '*[^0-9a-f]*'),
    snapshot_signature VARCHAR(64) NOT NULL CHECK (length(snapshot_signature) = 64 AND snapshot_signature NOT GLOB '*[^0-9a-f]*'),
    class_id VARCHAR(32) NOT NULL CHECK (length(class_id) = 32 AND class_id NOT GLOB '*[^0-9A-F]*'),
    clipped_samples INTEGER NOT NULL CHECK (clipped_samples >= 0),
    latency_samples INTEGER NOT NULL CHECK (latency_samples BETWEEN 0 AND 480000),
    created_at VARCHAR(32) NOT NULL,
    CHECK (artifact_id != source_artifact_id),
    UNIQUE (request_id),
    FOREIGN KEY (artifact_id) REFERENCES music_artifacts(id) ON DELETE RESTRICT,
    FOREIGN KEY (source_artifact_id) REFERENCES music_artifacts(id) ON DELETE RESTRICT
)'''
