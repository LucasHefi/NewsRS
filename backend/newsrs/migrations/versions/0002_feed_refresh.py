"""Track successful refreshes and prevent duplicates within a feed.

Revision ID: 0002_feed_refresh
Revises: 0001_feeds_articles
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_feed_refresh"
down_revision = "0001_feeds_articles"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("feeds", sa.Column("last_fetched_at", sa.String(32)))
    # If an older database contains duplicates, fail rather than discard provenance.
    op.create_index("uq_articles_feed_external_id", "articles", ["feed_id", "external_id"], unique=True)
    op.create_index("uq_articles_feed_url", "articles", ["feed_id", "url"], unique=True)


def downgrade():
    op.drop_index("uq_articles_feed_url", table_name="articles")
    op.drop_index("uq_articles_feed_external_id", table_name="articles")
    op.drop_column("feeds", "last_fetched_at")
