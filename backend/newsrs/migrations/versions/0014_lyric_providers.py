"""Record the provider for each generated lyric without changing legacy origins.

Revision ID: 0014_lyric_providers
Revises: 0013_model_settings
"""
from alembic import op
import sqlalchemy as sa

revision = '0014_lyric_providers'
down_revision = '0013_model_settings'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('lyric_generations', sa.Column('provider', sa.String(16),
        sa.CheckConstraint("provider IN ('local', 'openai', 'anthropic')", name='ck_lyric_generations_provider'),
        nullable=False, server_default='local'))


def downgrade():
    if op.get_bind().execute(sa.text("SELECT count(*) FROM lyric_generations WHERE provider != 'local'")).scalar():
        raise RuntimeError('Cannot discard cloud generation provenance.')
    op.drop_column('lyric_generations', 'provider')
