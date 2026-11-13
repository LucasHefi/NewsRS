"""Independent confirmation policy for opening the OBS filter dialog."""
STATEMENTS=(
 '''CREATE TABLE agent_obs_vst_dialog_policy (
    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 2147483647),
    mode TEXT NOT NULL CHECK(mode IN ('direct','review'))
 )''',
)
