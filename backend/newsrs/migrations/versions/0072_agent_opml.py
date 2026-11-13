"""Add reviewed agent OPML imports."""
from alembic import op
from newsrs.agent_opml_schema import STATEMENTS
revision='0072_agent_opml'
down_revision='0071_agent_feed_delete'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_opml_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_opml_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard OPML import history or policy.')
    op.drop_index('ix_agent_opml_requests_status')
    op.drop_table('agent_opml_requests')
    op.drop_table('agent_opml_policy')
