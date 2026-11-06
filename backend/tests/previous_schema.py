"""Construct older test databases by removing newer, unused schema additions."""


def remove_alert_history_schema(database):
    database.execute('DROP TABLE live_alert_events')
    database.execute('DROP TABLE live_alert_observation')
    database.execute('DROP TABLE visual_scene_agent_revisions')
    database.execute('DROP TABLE obs_alert_events')
    database.execute('DROP TABLE obs_alert_monitor')
    database.execute('DROP TABLE track_agent_decisions')
    database.execute('DROP TABLE generation_job_agent_events')
    database.execute('DROP TABLE lyric_agent_revisions')
    database.execute('DROP TABLE alert_events')
    database.execute('DROP TABLE alert_observation_state')


def remove_feed_assignment_schema(database):
    remove_alert_history_schema(database)
    database.execute('ALTER TABLE generation_jobs DROP COLUMN prevent_early_end')
    database.execute('DROP TABLE alert_thresholds')
    database.execute('DROP TABLE access_events')
    database.execute('DROP TABLE playlist_agent_events')
    database.execute('DROP TABLE article_agent_decisions')
    database.execute('DROP TABLE article_auto_selections')
    database.execute('DROP TABLE feed_selection_rules')
    database.execute('DROP TABLE vst3_parameter_settings')
    database.execute('DROP TABLE visual_scene_text_layers')
    database.execute('DROP TABLE vst3_publications')
    database.execute('DROP TABLE vst3_derivations')
    database.execute('ALTER TABLE playlist_events DROP COLUMN origin')
    database.execute('DROP TABLE playlist_playback_events')
    database.execute('DROP TABLE playlist_rules')
    database.execute('DROP TRIGGER feed_conflict_records_valid_assignment')
    database.execute('DROP TRIGGER feed_conflict_records_assignment_insert')
    database.execute('ALTER TABLE feed_conflict_records DROP COLUMN active_assignment_id')
    database.execute('DROP TABLE feed_conflict_assignments')
