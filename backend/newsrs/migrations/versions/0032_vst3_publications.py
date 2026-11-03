"""Keep a durable record while publishing a VST3 copy.

Revision ID: 0032_vst3_publications
Revises: 0031_vst3_derivations
"""
from alembic import op
from newsrs.vst3_publication_schema import STATEMENT

revision = '0032_vst3_publications'
down_revision = '0031_vst3_derivations'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(STATEMENT)


def downgrade():
    raise RuntimeError('Cannot discard unfinished VST3 publications.')
