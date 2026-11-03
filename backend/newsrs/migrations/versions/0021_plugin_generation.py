"""Preserve plugin identity for generated text.

Revision ID: 0021_plugin_generation
Revises: 0020_lyric_sources
"""
from alembic import op
from newsrs.plugin_generation_schema import STATEMENTS

revision = '0021_plugin_generation'
down_revision = '0020_lyric_sources'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    op.drop_table('plugin_generations')
