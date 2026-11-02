"""Add a persistent manually ordered playlist and revision history.

Revision ID: 0012_playlist
Revises: 0011_track_decisions
"""
from alembic import op
import sqlalchemy as sa

revision = "0012_playlist"
down_revision = "0011_track_decisions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("playlist_state",
        sa.Column("id", sa.String(16), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint("id = 'main' AND revision >= 0", name="ck_playlist_state"))
    op.execute("INSERT INTO playlist_state (id, revision) VALUES ('main', 0)")
    op.create_table("playlist_entries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("artifact_id", sa.String(36), sa.ForeignKey("music_artifacts.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("position", sa.Integer(), nullable=False, unique=True),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.CheckConstraint("position >= 0", name="ck_playlist_entry_position"))
    op.create_table("playlist_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False, unique=True),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("artifact_id", sa.String(36), sa.ForeignKey("music_artifacts.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("order_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.CheckConstraint("revision > 0 AND action IN ('added', 'removed', 'reordered')", name="ck_playlist_event"))


def downgrade():
    op.drop_table("playlist_events")
    op.drop_table("playlist_entries")
    op.drop_table("playlist_state")
