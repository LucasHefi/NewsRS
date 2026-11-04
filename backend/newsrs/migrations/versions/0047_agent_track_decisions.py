"""Preserve agent track decision provenance.

Revision ID: 0047_agent_track_decisions
Revises: 0046_agent_job_events
"""
from alembic import op
import sqlalchemy as sa
from newsrs.agent_track_schema import STATEMENTS

revision = '0047_agent_track_decisions'
down_revision = '0046_agent_job_events'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM track_agent_decisions LIMIT 1')).first():
        raise RuntimeError('Cannot discard agent track decision provenance.')
    op.drop_table('track_agent_decisions')
