"""Save reusable settings for an exact VST3 snapshot and class.

Revision ID: 0036_vst3_settings
Revises: 0035_vst3_tail
"""
from alembic import op
import sqlalchemy as sa

from newsrs.vst3_settings_schema import STATEMENTS

revision = '0036_vst3_settings'
down_revision = '0035_vst3_tail'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM vst3_parameter_settings LIMIT 1')).first():
        raise RuntimeError('Cannot discard saved VST3 parameter settings.')
    op.drop_table('vst3_parameter_settings')
