"""Keep an immutable sequence of editorial decisions per audio artifact.

Revision ID: 0011_track_decisions
Revises: 0010_music_artifacts
"""
from alembic import op
import sqlalchemy as sa

revision = "0011_track_decisions"
down_revision = "0010_music_artifacts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("track_decisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("artifact_id", sa.String(36), sa.ForeignKey("music_artifacts.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.CheckConstraint("sequence > 0", name="ck_track_decisions_sequence"),
        sa.CheckConstraint("decision IN ('approved', 'rejected', 'draft')", name="ck_track_decisions_decision"),
        sa.UniqueConstraint("artifact_id", "sequence", name="uq_track_decisions_sequence"),
    )


def downgrade():
    op.drop_table("track_decisions")
