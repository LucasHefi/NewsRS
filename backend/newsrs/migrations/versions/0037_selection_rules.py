"""Opt-in source selection rules and immutable decision provenance.

Revision ID: 0037_selection_rules
Revises: 0036_vst3_settings
"""
from alembic import op
import sqlalchemy as sa

from newsrs.selection_rule_schema import STATEMENTS

revision = '0037_selection_rules'
down_revision = '0036_vst3_settings'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    bind = op.get_bind()
    if (bind.execute(sa.text('SELECT 1 FROM feed_selection_rules LIMIT 1')).first()
            or bind.execute(sa.text('SELECT 1 FROM article_auto_selections LIMIT 1')).first()):
        raise RuntimeError('Cannot discard automatic selection rules or their history.')
    op.drop_table('article_auto_selections')
    op.drop_table('feed_selection_rules')
