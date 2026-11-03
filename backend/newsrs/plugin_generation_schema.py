"""Immutable plugin identity linked to a lyric-generation attempt."""
STATEMENTS = (
    '''CREATE TABLE plugin_generations (
        generation_id VARCHAR(36) NOT NULL PRIMARY KEY,
        plugin_id VARCHAR(63) NOT NULL CHECK (length(plugin_id) BETWEEN 2 AND 63 AND substr(plugin_id, 1, 1) GLOB '[a-z]' AND plugin_id NOT GLOB '*[^a-z0-9-]*'),
        plugin_version VARCHAR(128) NOT NULL CHECK (length(plugin_version) BETWEEN 5 AND 64),
        manifest_sha256 VARCHAR(64) NOT NULL CHECK (length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^a-f0-9]*'),
        entrypoint_sha256 VARCHAR(64) NOT NULL CHECK (length(entrypoint_sha256) = 64 AND entrypoint_sha256 NOT GLOB '*[^a-f0-9]*'),
        FOREIGN KEY (generation_id) REFERENCES lyric_generations(id) ON DELETE RESTRICT
    )''',
    '''CREATE TRIGGER plugin_generations_valid_insert BEFORE INSERT ON plugin_generations
        WHEN NOT EXISTS (SELECT 1 FROM lyric_generations g WHERE g.id=NEW.generation_id
                         AND g.provider='local' AND g.endpoint='plugin://' || NEW.plugin_id)
        BEGIN SELECT RAISE(ABORT, 'plugin provenance does not match generation'); END''',
    '''CREATE TRIGGER plugin_generations_immutable_update BEFORE UPDATE ON plugin_generations
        BEGIN SELECT RAISE(ABORT, 'plugin provenance is immutable'); END''',
    '''CREATE TRIGGER plugin_generations_immutable_delete BEFORE DELETE ON plugin_generations
        BEGIN SELECT RAISE(ABORT, 'plugin provenance is immutable'); END''',
)
