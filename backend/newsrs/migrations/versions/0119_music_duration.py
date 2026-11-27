"""Extend YuE2 preset durations while preserving immutable revisions."""
from alembic import op

from newsrs.creation_set_schema import rebuild_duration_constraint

revision = '0119_music_duration'
down_revision = '0118_song_wizard'
branch_labels = None
depends_on = None


def upgrade():
    rebuild_duration_constraint(op.get_bind().exec_driver_sql)


def downgrade():
    rebuild_duration_constraint(op.get_bind().exec_driver_sql, extended=False)
