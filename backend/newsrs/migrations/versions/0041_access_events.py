"""Record optional shared-login events.

Revision ID: 0041_access_events
Revises: 0040_agent_playlist
"""
from alembic import op
import sqlalchemy as sa

from newsrs.access_event_schema import STATEMENTS

revision = '0041_access_events'
down_revision = '0040_agent_playlist'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM access_events LIMIT 1')).first():
        raise RuntimeError('Cannot discard access history.')
    op.drop_table('access_events')
