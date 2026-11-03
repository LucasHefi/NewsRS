"""Add an opt-in approval-to-playlist rule and event origin.

Revision ID: 0030_playlist_autofill
Revises: 0029_playback_history
"""
from alembic import op
from newsrs.playlist_autofill_schema import STATEMENTS

revision = '0030_playlist_autofill'
down_revision = '0029_playback_history'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Cannot discard automatic playlist rule or event origin.')
