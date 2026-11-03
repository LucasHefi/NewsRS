"""Version the creation of articles from reviewed RSS observations.

Revision ID: 0027_feed_creations
Revises: 0026_feed_assignments

No DDL is necessary. Older application versions do not understand the new
assignment evidence and must not open a database containing it as current.
"""
revision = '0027_feed_creations'
down_revision = '0026_feed_assignments'
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    raise RuntimeError('Cannot discard reviewed RSS creation provenance.')
