"""Track the provenance of rendered VST3 derivatives.

Revision ID: 0031_vst3_derivations
Revises: 0030_playlist_autofill
"""
from alembic import op
from newsrs.vst3_derivation_schema import STATEMENT

revision = '0031_vst3_derivations'
down_revision = '0030_playlist_autofill'
branch_labels = None
depends_on = None


def upgrade():
    op.execute(STATEMENT)


def downgrade():
    raise RuntimeError('Cannot discard VST3 derivative provenance.')
