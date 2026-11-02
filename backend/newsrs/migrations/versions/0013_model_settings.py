"""Record model source selection and revision-specific acknowledgments.

Revision ID: 0013_model_settings
Revises: 0012_playlist
"""
from alembic import op
import sqlalchemy as sa

revision = '0013_model_settings'
down_revision = '0012_playlist'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('music_model_preferences',
        sa.Column('id', sa.String(16), primary_key=True),
        sa.Column('source', sa.String(16), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.CheckConstraint("id = 'main' AND source IN ('local_studio', 'managed') AND revision >= 0", name='ck_music_model_preferences'))
    op.execute("INSERT INTO music_model_preferences (id, source, revision) VALUES ('main', 'local_studio', 0)")
    op.create_table('model_license_acknowledgments',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('repository', sa.String(120), nullable=False),
        sa.Column('revision', sa.String(40), nullable=False),
        sa.Column('license_id', sa.String(32), nullable=False),
        sa.Column('license_url', sa.String(500), nullable=False),
        sa.Column('created_at', sa.String(32), nullable=False),
        sa.UniqueConstraint('repository', 'revision', 'license_id', name='uq_model_license_ack'))


def downgrade():
    op.drop_table('model_license_acknowledgments')
    op.drop_table('music_model_preferences')
