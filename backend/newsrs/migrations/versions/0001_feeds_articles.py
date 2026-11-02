"""Initial feed and article provenance tables.

Revision ID: 0001_feeds_articles
Revises: None
"""
from alembic import op
import sqlalchemy as sa

revision = "0001_feeds_articles"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "feeds",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("url", sa.String(2048), nullable=False, unique=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("etag", sa.String(1024)),
        sa.Column("last_modified", sa.String(256)),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False),
        sa.CheckConstraint("enabled IN (0, 1)", name="ck_feeds_enabled"),
    )
    op.create_table(
        "articles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("feed_id", sa.String(36), sa.ForeignKey("feeds.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("identity_key", sa.String(64), nullable=False),
        sa.Column("external_id", sa.String(2048)),
        sa.Column("url", sa.String(2048)),
        sa.Column("title", sa.String(1000), nullable=False),
        sa.Column("summary", sa.Text()),
        sa.Column("published_at", sa.String(32)),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.Column("updated_at", sa.String(32), nullable=False),
        sa.UniqueConstraint("feed_id", "identity_key", name="uq_articles_feed_identity"),
    )
    op.create_index("ix_articles_feed_published", "articles", ["feed_id", "published_at"])
    op.create_table(
        "article_decisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("article_id", sa.String(36), sa.ForeignKey("articles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("created_at", sa.String(32), nullable=False),
        sa.CheckConstraint("decision IN ('selected', 'rejected', 'deferred')", name="ck_article_decisions_decision"),
    )
    op.create_index("ix_article_decisions_article_created", "article_decisions", ["article_id", "created_at"])


def downgrade():
    op.drop_index("ix_article_decisions_article_created", table_name="article_decisions")
    op.drop_table("article_decisions")
    op.drop_index("ix_articles_feed_published", table_name="articles")
    op.drop_table("articles")
    op.drop_table("feeds")
