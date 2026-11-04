"""Preserve agent queue event provenance.

Revision ID: 0046_agent_job_events
Revises: 0045_agent_lyrics
"""
from alembic import op
import sqlalchemy as sa
from newsrs.agent_job_schema import STATEMENTS

revision = '0046_agent_job_events'
down_revision = '0045_agent_lyrics'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM generation_job_agent_events LIMIT 1')).first():
        raise RuntimeError('Cannot discard agent job provenance.')
    op.drop_table('generation_job_agent_events')
