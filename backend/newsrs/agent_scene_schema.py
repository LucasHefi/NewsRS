"""Provenance of visual scene revisions created through the agent API."""
STATEMENTS = (
    '''CREATE TABLE visual_scene_agent_revisions (
        scene_id VARCHAR(36) NOT NULL,
        sequence INTEGER NOT NULL,
        PRIMARY KEY (scene_id, sequence),
        FOREIGN KEY (scene_id, sequence) REFERENCES visual_scene_revisions(scene_id, sequence) ON DELETE RESTRICT
    )''',
    '''CREATE TRIGGER visual_scene_agent_revisions_no_update BEFORE UPDATE ON visual_scene_agent_revisions
        BEGIN SELECT RAISE(ABORT, 'visual scene provenance is immutable'); END''',
    '''CREATE TRIGGER visual_scene_agent_revisions_no_delete BEFORE DELETE ON visual_scene_agent_revisions
        BEGIN SELECT RAISE(ABORT, 'visual scene provenance is immutable'); END''',
)
