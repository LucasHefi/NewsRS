"""Add explicit user review policy and durable agent track proposals."""
from alembic import op
from newsrs.agent_review_schema import STATEMENTS

revision = '0054_agent_reviews'
down_revision = '0053_creation_sets'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS: op.execute(statement)


def downgrade():
    connection = op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_track_reviews LIMIT 1').first() or
            connection.exec_driver_sql('SELECT 1 FROM agent_review_policy LIMIT 1').first()):
        raise RuntimeError('Cannot discard agent review settings or history.')
    op.drop_index('ix_agent_track_reviews_status')
    op.drop_table('agent_track_reviews')
    op.drop_table('agent_review_policy')
