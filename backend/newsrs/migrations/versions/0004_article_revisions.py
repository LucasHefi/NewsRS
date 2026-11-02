"""Preserve article snapshots and bind new decisions to a snapshot.

Revision ID: 0004_article_revisions
Revises: 0003_feed_schedule
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "0004_article_revisions"
down_revision = "0003_feed_schedule"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "article_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("article_id", sa.String(36), sa.ForeignKey("articles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.String(2048)),
        sa.Column("url", sa.String(2048)),
        sa.Column("title", sa.String(1000), nullable=False),
        sa.Column("summary", sa.Text()),
        sa.Column("published_at", sa.String(32)),
        sa.Column("captured_at", sa.String(32), nullable=False),
        sa.Column("inferred", sa.Boolean(), nullable=False),
        sa.CheckConstraint("inferred IN (0, 1)", name="ck_article_revisions_inferred"),
        sa.CheckConstraint("sequence > 0", name="ck_article_revisions_sequence"),
        sa.UniqueConstraint("article_id", "sequence", name="uq_article_revisions_sequence"),
    )
    # SQLite supports a nullable REFERENCES column in ADD COLUMN, while
    # Alembic's separate ADD CONSTRAINT operation does not.
    op.execute("ALTER TABLE article_decisions ADD COLUMN revision_id VARCHAR(36) REFERENCES article_revisions (id)")
    op.add_column("article_decisions", sa.Column("sequence", sa.Integer()))
    # Preserve the previous row order exactly once, then use stable explicit
    # per-article sequence numbers instead of volatile SQLite rowids.
    op.execute("""WITH ranked AS (
        SELECT id, row_number() OVER (PARTITION BY article_id ORDER BY rowid) AS seq FROM article_decisions
    ) UPDATE article_decisions SET sequence = (SELECT seq FROM ranked WHERE ranked.id = article_decisions.id)""")
    op.create_index("uq_article_decisions_sequence", "article_decisions", ["article_id", "sequence"], unique=True)
    for action in ("INSERT", "UPDATE"):
        op.execute(f"""CREATE TRIGGER ck_decision_sequence_{action.lower()} BEFORE {action} ON article_decisions
            WHEN NEW.sequence IS NULL OR NEW.sequence < 1
            BEGIN SELECT RAISE(ABORT, 'Decision sequence must be positive'); END""")
        op.execute(f"""CREATE TRIGGER ck_decision_revision_{action.lower()} BEFORE {action} ON article_decisions
            WHEN NEW.revision_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM article_revisions WHERE id = NEW.revision_id AND article_id = NEW.article_id
            ) BEGIN SELECT RAISE(ABORT, 'Revision does not belong to article'); END""")
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    op.get_bind().execute(sa.text(
        "INSERT INTO article_revisions (id, article_id, sequence, external_id, url, title, summary, published_at, captured_at, inferred) "
        "SELECT lower(hex(randomblob(16))), id, 1, external_id, url, title, summary, published_at, :now, 1 FROM articles"
    ), {"now": now})
    # Older decisions remain unbound: we cannot know which historical text they saw.


def downgrade():
    op.execute("DROP TRIGGER ck_decision_revision_update")
    op.execute("DROP TRIGGER ck_decision_revision_insert")
    op.execute("DROP TRIGGER ck_decision_sequence_update")
    op.execute("DROP TRIGGER ck_decision_sequence_insert")
    op.drop_index("uq_article_decisions_sequence", table_name="article_decisions")
    op.drop_column("article_decisions", "sequence")
    op.drop_column("article_decisions", "revision_id")
    op.drop_table("article_revisions")
