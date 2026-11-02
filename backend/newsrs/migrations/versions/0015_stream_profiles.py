"""Store independently editable stream profile drafts and their history.

Revision ID: 0015_stream_profiles
Revises: 0014_lyric_providers
"""
from alembic import op
import sqlalchemy as sa
from newsrs.stream_schema import STATEMENTS

revision = '0015_stream_profiles'
down_revision = '0014_lyric_providers'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().execute(sa.text('SELECT COUNT(*) FROM stream_profiles')).scalar():
        raise RuntimeError('Cannot discard saved stream profiles.')
    op.drop_table('stream_profile_revisions')
    op.drop_table('stream_profiles')
