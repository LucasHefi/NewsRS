"""Preserve the selected VST3 effect tail in recoverable copies.

Revision ID: 0035_vst3_tail
Revises: 0034_vst3_parameters
"""
from alembic import op
import sqlalchemy as sa
from newsrs.vst3_tail_schema import STATEMENTS

revision = '0035_vst3_tail'
down_revision = '0034_vst3_parameters'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    connection = op.get_bind()
    for table in ('vst3_derivations', 'vst3_publications'):
        if connection.execute(sa.text(f'SELECT 1 FROM {table} WHERE tail_seconds != 0 LIMIT 1')).first():
            raise RuntimeError('Cannot discard VST3 effect tail provenance.')
    for table in ('vst3_derivations', 'vst3_publications'):
        op.drop_column(table, 'tail_seconds')
