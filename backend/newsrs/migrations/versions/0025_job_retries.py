"""Record explicit retry provenance without modifying existing jobs.

Revision ID: 0025_job_retries
Revises: 0024_feed_conflict_records
"""
from alembic import op
from newsrs.job_retry_schema import STATEMENTS

revision = '0025_job_retries'
down_revision = '0024_feed_conflict_records'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    raise RuntimeError('Cannot discard music retry provenance.')
