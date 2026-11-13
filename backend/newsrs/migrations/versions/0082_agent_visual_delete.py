"""Add durable agent visual deletion policy and receipts."""
from alembic import op
from newsrs.agent_visual_delete_schema import STATEMENTS
revision = '0082_agent_visual_delete'
down_revision = '0081_agent_visual_import'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_visual_delete_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_visual_delete_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard visual deletion history or policy.')
    op.drop_index('ix_agent_visual_delete_status')
    op.drop_table('agent_visual_delete_requests')
    op.drop_table('agent_visual_delete_policy')
