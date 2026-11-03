"""Preserve additional confirmed sources for generated lyrics.

Revision ID: 0020_lyric_sources
Revises: 0019_visual_transition
"""
from alembic import op
from newsrs.lyric_sources_schema import STATEMENTS

revision = '0020_lyric_sources'
down_revision = '0019_visual_transition'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    op.drop_table('lyric_document_sources')
    op.drop_table('lyric_generation_sources')
