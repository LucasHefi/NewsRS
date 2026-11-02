"""Add opt-in feed scheduling and bounded retry state.

Revision ID: 0003_feed_schedule
Revises: 0002_feed_refresh
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_feed_schedule"
down_revision = "0002_feed_refresh"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("feeds", sa.Column("refresh_interval_minutes", sa.Integer(),
                  sa.CheckConstraint("refresh_interval_minutes IS NULL OR refresh_interval_minutes BETWEEN 5 AND 1440", name="ck_feeds_refresh_interval")))
    op.add_column("feeds", sa.Column("next_refresh_at", sa.String(32)))
    op.add_column("feeds", sa.Column("refresh_failures", sa.Integer(),
                  sa.CheckConstraint("refresh_failures >= 0", name="ck_feeds_refresh_failures"), nullable=False, server_default=sa.text("0")))
    op.add_column("feeds", sa.Column("last_refresh_error", sa.String(500)))
    op.add_column("feeds", sa.Column("refresh_lease_until", sa.String(32)))
    op.add_column("feeds", sa.Column("refresh_lease_token", sa.String(36)))
    op.create_index("ix_feeds_refresh_due", "feeds", ["enabled", "next_refresh_at"])


def downgrade():
    op.drop_index("ix_feeds_refresh_due", table_name="feeds")
    for column in ("refresh_lease_token", "refresh_lease_until", "last_refresh_error", "refresh_failures", "next_refresh_at", "refresh_interval_minutes"):
        op.drop_column("feeds", column)
