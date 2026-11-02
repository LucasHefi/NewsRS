"""Create versioned local prompt templates.

Revision ID: 0005_prompts
Revises: 0004_article_revisions
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_prompts"
down_revision = "0004_article_revisions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "prompt_templates",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False),
        sa.CheckConstraint("enabled IN (0, 1)", name="ck_prompt_templates_enabled"),
    )
    op.create_table(
        "prompt_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("template_id", sa.String(36), sa.ForeignKey("prompt_templates.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("instruction", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.CheckConstraint("sequence > 0", name="ck_prompt_revisions_sequence"),
        sa.UniqueConstraint("template_id", "sequence", name="uq_prompt_revisions_sequence"),
    )


def downgrade():
    op.drop_table("prompt_revisions")
    op.drop_table("prompt_templates")
