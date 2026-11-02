"""Add imported visual media and versioned slideshow drafts.

Revision ID: 0016_visual_media
Revises: 0015_stream_profiles
"""
from alembic import op
import sqlalchemy as sa
from newsrs.visual_schema import STATEMENTS

revision = '0016_visual_media'
down_revision = '0015_stream_profiles'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text('SELECT count(*) FROM visual_assets')).scalar() or bind.execute(sa.text('SELECT count(*) FROM visual_scenes')).scalar():
        raise RuntimeError('Cannot discard imported media or scenes.')
    op.drop_table('visual_scene_items')
    op.drop_table('visual_scene_revisions')
    op.drop_table('visual_scenes')
    op.drop_table('visual_assets')
