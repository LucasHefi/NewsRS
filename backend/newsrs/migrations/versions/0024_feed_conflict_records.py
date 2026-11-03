"""Persist ambiguous feed observations and explicit skip decisions.

Revision ID: 0024_feed_conflict_records
Revises: 0023_feed_conflicts
"""
from alembic import op
from newsrs.feed_conflict_record_schema import STATEMENTS

revision = '0024_feed_conflict_records'
down_revision = '0023_feed_conflicts'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Cannot discard feed conflict evidence and decisions.')
