"""Remember playlist rules without resuming playback.

Revision ID: 0028_playlist_rules
Revises: 0027_feed_creations
"""
from alembic import op
from newsrs.playlist_rules_schema import STATEMENT

revision = '0028_playlist_rules'
down_revision = '0027_feed_creations'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(STATEMENT)


def downgrade():
    raise RuntimeError('Cannot discard saved playlist rules.')
