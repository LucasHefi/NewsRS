"""Record whether a prompt revision was written locally or imported.

Revision ID: 0008_prompt_origin
Revises: 0007_jobs
"""
from alembic import op
import sqlalchemy as sa

revision = "0008_prompt_origin"
down_revision = "0007_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("prompt_revisions", sa.Column("origin", sa.String(16),
                  sa.CheckConstraint("origin IN ('local', 'imported')", name="ck_prompt_revisions_origin"),
                  nullable=False, server_default="local"))


def downgrade():
    op.drop_column("prompt_revisions", "origin")
