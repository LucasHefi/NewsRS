"""Coordinate playlist playback across app processes.

Revision ID: 0017_playback_lease
Revises: 0016_visual_media
"""
from alembic import op
from newsrs.playback_schema import STATEMENTS

revision = '0017_playback_lease'
down_revision = '0016_visual_media'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    op.drop_table('playlist_playback_lease')
