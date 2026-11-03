"""Add immutable, independently positioned text layers to scenes.

Revision ID: 0033_visual_text_layers
Revises: 0032_vst3_publications
"""
from alembic import op
import sqlalchemy as sa
from newsrs.visual_text_layer_schema import STATEMENTS

revision = '0033_visual_text_layers'
down_revision = '0032_vst3_publications'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT count(*) FROM visual_scene_text_layers')).scalar():
        raise RuntimeError('Cannot discard scene text layer history.')
    op.drop_table('visual_scene_text_layers')
