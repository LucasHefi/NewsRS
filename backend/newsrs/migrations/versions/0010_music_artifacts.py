"""Record music worker parameters and finalized audio metadata.

Revision ID: 0010_music_artifacts
Revises: 0009_lyric_generation
"""
from alembic import op
import sqlalchemy as sa

revision = "0010_music_artifacts"
down_revision = "0009_lyric_generation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("generation_jobs", sa.Column("style", sa.String(500), nullable=False, server_default=""))
    op.add_column("generation_jobs", sa.Column("steps", sa.Integer(), nullable=False, server_default="8"))
    op.create_table("music_artifacts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("generation_jobs.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("frames", sa.Integer(), nullable=False),
        sa.Column("sample_rate", sa.Integer(), nullable=False),
        sa.Column("channels", sa.Integer(), nullable=False),
        sa.Column("sample_width", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.CheckConstraint("size_bytes > 0 AND frames > 0 AND sample_rate = 48000 AND channels = 2 AND sample_width = 2", name="ck_music_artifacts_format"),
    )


def downgrade():
    op.drop_table("music_artifacts")
    op.drop_column("generation_jobs", "steps")
    op.drop_column("generation_jobs", "style")
