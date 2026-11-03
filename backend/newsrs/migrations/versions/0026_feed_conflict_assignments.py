"""Record explicit editorial assignment of RSS conflicts.

Revision ID: 0026_feed_assignments
Revises: 0025_job_retries
"""
from alembic import op
from newsrs.feed_conflict_assignment_schema import STATEMENTS

revision = '0026_feed_assignments'
down_revision = '0025_job_retries'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Cannot discard RSS assignment provenance.')
