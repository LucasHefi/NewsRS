"""Preserve agent-origin lyric revisions and creation idempotency.

Revision ID: 0045_agent_lyrics
Revises: 0044_alert_history
"""
from alembic import op
import sqlalchemy as sa
from newsrs.agent_lyric_schema import STATEMENTS

revision = '0045_agent_lyrics'
down_revision = '0044_alert_history'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM lyric_agent_revisions LIMIT 1')).first():
        raise RuntimeError('Cannot discard agent lyric provenance.')
    op.drop_table('lyric_agent_revisions')
