"""Add durable, user-configured agent article reviews."""
from alembic import op
from newsrs.agent_article_review_schema import STATEMENTS
revision = '0057_agent_article_review'
down_revision = '0056_agent_prompt_metadata'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    connection=op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_article_policy LIMIT 1').first() or
        connection.exec_driver_sql('SELECT 1 FROM agent_article_requests LIMIT 1').first()):
        raise RuntimeError('Cannot discard article review policy or requests.')
    op.drop_index('ix_agent_article_requests_status')
    op.drop_table('agent_article_requests')
    op.drop_table('agent_article_policy')
