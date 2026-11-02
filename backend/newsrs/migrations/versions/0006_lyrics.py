"""Create manually authored, versioned lyrics with source provenance.

Revision ID: 0006_lyrics
Revises: 0005_prompts
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_lyrics"
down_revision = "0005_prompts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "lyric_documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("article_revision_id", sa.String(36), sa.ForeignKey("article_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("selection_decision_id", sa.String(36), sa.ForeignKey("article_decisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_title", sa.String(300), nullable=False),
        sa.Column("source_url", sa.String(2048), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
    )
    op.execute("""CREATE TRIGGER lyric_source_selection_insert BEFORE INSERT ON lyric_documents
        WHEN NOT EXISTS (SELECT 1 FROM article_decisions d WHERE d.id = NEW.selection_decision_id
                         AND d.revision_id = NEW.article_revision_id AND d.decision = 'selected')
        BEGIN SELECT RAISE(ABORT, 'lyric source must match a selected article revision'); END""")
    op.execute("""CREATE TRIGGER lyric_source_selection_update BEFORE UPDATE OF article_revision_id, selection_decision_id ON lyric_documents
        WHEN NOT EXISTS (SELECT 1 FROM article_decisions d WHERE d.id = NEW.selection_decision_id
                         AND d.revision_id = NEW.article_revision_id AND d.decision = 'selected')
        BEGIN SELECT RAISE(ABORT, 'lyric source must match a selected article revision'); END""")
    op.create_table(
        "lyric_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("lyric_documents.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.CheckConstraint("sequence > 0", name="ck_lyric_revisions_sequence"),
        sa.CheckConstraint("status IN ('draft', 'approved')", name="ck_lyric_revisions_status"),
        sa.UniqueConstraint("document_id", "sequence", name="uq_lyric_revisions_sequence"),
    )


def downgrade():
    op.drop_table("lyric_revisions")
    op.drop_table("lyric_documents")
