"""Record parameter values for recoverable VST3 renders.

Revision ID: 0034_vst3_parameters
Revises: 0033_visual_text_layers
"""
from alembic import op
import sqlalchemy as sa
from newsrs.vst3_parameter_schema import STATEMENTS

revision = '0034_vst3_parameters'
down_revision = '0033_visual_text_layers'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    connection = op.get_bind()
    for table in ('vst3_derivations', 'vst3_publications'):
        if connection.execute(sa.text(f"SELECT 1 FROM {table} WHERE parameters_json != '[]' LIMIT 1")).first():
            raise RuntimeError('Cannot discard VST3 parameter provenance.')
    for table in ('vst3_derivations', 'vst3_publications'):
        op.drop_column(table, 'parameters_json')
