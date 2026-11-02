"""Record local text generation and its exact inputs.

Revision ID: 0009_lyric_generation
Revises: 0008_prompt_origin
"""
from alembic import op
import sqlalchemy as sa

revision = "0009_lyric_generation"
down_revision = "0008_prompt_origin"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("lyric_documents", sa.Column("origin", sa.String(16),
        sa.CheckConstraint("origin IN ('manual', 'local_ai')", name="ck_lyric_documents_origin"),
        nullable=False, server_default="manual"))
    op.create_table("lyric_generations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("request_key", sa.String(36), nullable=False, unique=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("article_revision_id", sa.String(36), sa.ForeignKey("article_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("selection_decision_id", sa.String(36), sa.ForeignKey("article_decisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("prompt_revision_id", sa.String(36), sa.ForeignKey("prompt_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("prompt_name", sa.String(160), nullable=False),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("lyric_documents.id", ondelete="RESTRICT"), unique=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("model_requested", sa.String(200), nullable=False),
        sa.Column("model_returned", sa.String(200)),
        sa.Column("endpoint", sa.String(128), nullable=False),
        sa.Column("system_instruction", sa.Text(), nullable=False),
        sa.Column("source_message", sa.Text(), nullable=False),
        sa.Column("output_limit", sa.Integer(), nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer()),
        sa.Column("output_tokens", sa.Integer()),
        sa.Column("failure_code", sa.String(32)),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False),
        sa.CheckConstraint("status IN ('running', 'completed', 'failed', 'interrupted')", name="ck_lyric_generations_status"),
        sa.CheckConstraint("(status = 'completed' AND document_id IS NOT NULL) OR (status != 'completed' AND document_id IS NULL)", name="ck_lyric_generations_document"),
        sa.CheckConstraint("output_limit BETWEEN 1 AND 8192 AND timeout_seconds BETWEEN 1 AND 120", name="ck_lyric_generations_limits"),
    )


def downgrade():
    op.drop_table("lyric_generations")
    op.drop_column("lyric_documents", "origin")
