"""Persist explicitly reported playback starts without resuming playback.

Revision ID: 0029_playback_history
Revises: 0028_playlist_rules
"""
from alembic import op
from newsrs.playback_history_schema import STATEMENTS

revision = '0029_playback_history'
down_revision = '0028_playlist_rules'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Cannot discard playback history.')
