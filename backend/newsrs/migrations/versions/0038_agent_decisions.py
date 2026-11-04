"""Track decisions made with the agent news-write capability.

Revision ID: 0038_agent_decisions
Revises: 0037_selection_rules
"""
from alembic import op
import sqlalchemy as sa

from newsrs.agent_article_schema import STATEMENTS

revision = '0038_agent_decisions'
down_revision = '0037_selection_rules'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM article_agent_decisions LIMIT 1')).first():
        raise RuntimeError('Cannot discard agent decision provenance.')
    op.drop_table('article_agent_decisions')
