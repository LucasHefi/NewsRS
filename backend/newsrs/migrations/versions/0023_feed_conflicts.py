"""Record unresolved matches from the last complete feed refresh.

Revision ID: 0023_feed_conflicts
Revises: 0022_visual_overlays
"""
from alembic import op
from newsrs.feed_conflict_schema import STATEMENT

revision = '0023_feed_conflicts'
down_revision = '0022_visual_overlays'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(STATEMENT)


def downgrade():
    raise RuntimeError('Cannot discard the last feed conflict status.')
