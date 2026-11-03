"""Add versioned image overlay layers.

Revision ID: 0022_visual_overlays
Revises: 0021_plugin_generation
"""
from alembic import op
import sqlalchemy as sa
from newsrs.visual_overlay_schema import STATEMENTS

revision = '0022_visual_overlays'
down_revision = '0021_plugin_generation'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT count(*) FROM visual_scene_overlays')).scalar():
        raise RuntimeError('Cannot discard scene overlay history.')
    op.drop_table('visual_scene_overlays')
