"""Create durable, fenced music job records and their audit events.

Revision ID: 0007_jobs
Revises: 0006_lyrics
"""
from alembic import op
import sqlalchemy as sa

revision = "0007_jobs"
down_revision = "0006_lyrics"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("generation_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("lyric_revision_id", sa.String(36), sa.ForeignKey("lyric_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("engine", sa.String(16), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("lease_until", sa.String(32)),
        sa.Column("progress", sa.Float()),
        sa.Column("result_id", sa.String(36), unique=True),
        sa.Column("failure_code", sa.String(32)),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False),
        sa.CheckConstraint("status IN ('queued', 'running', 'cancel_requested', 'interrupted', 'failed', 'cancelled', 'succeeded')", name="ck_jobs_status"),
        sa.CheckConstraint("attempt >= 0 AND max_attempts BETWEEN 1 AND 10 AND attempt <= max_attempts", name="ck_jobs_attempts"),
        sa.CheckConstraint("duration_seconds BETWEEN 1 AND 600", name="ck_jobs_duration"),
        sa.CheckConstraint("progress IS NULL OR (progress >= 0 AND progress <= 1)", name="ck_jobs_progress"),
        sa.CheckConstraint("(status IN ('running', 'cancel_requested') AND lease_token IS NOT NULL AND lease_until IS NOT NULL) OR (status NOT IN ('running', 'cancel_requested') AND lease_token IS NULL AND lease_until IS NULL)", name="ck_jobs_lease"),
        sa.CheckConstraint("(status = 'succeeded' AND result_id IS NOT NULL) OR (status != 'succeeded' AND result_id IS NULL)", name="ck_jobs_result"),
    )
    op.create_index("ix_jobs_status_created", "generation_jobs", ["status", "created_at", "id"])
    op.create_table("generation_job_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("generation_jobs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.CheckConstraint("sequence > 0 AND attempt >= 0", name="ck_job_events_sequence"),
        sa.UniqueConstraint("job_id", "sequence", name="uq_job_events_sequence"),
    )


def downgrade():
    op.drop_table("generation_job_events")
    op.drop_index("ix_jobs_status_created", table_name="generation_jobs")
    op.drop_table("generation_jobs")
