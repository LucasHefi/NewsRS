"""Track playlist changes made via the agent write capability.

Revision ID: 0040_agent_playlist
Revises: 0039_vst3_chain
"""
from alembic import op
import sqlalchemy as sa

from newsrs.agent_playlist_schema import STATEMENTS

revision = '0040_agent_playlist'
down_revision = '0039_vst3_chain'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM playlist_agent_events LIMIT 1')).first():
        raise RuntimeError('Cannot discard agent playlist provenance.')
    op.drop_table('playlist_agent_events')
