"""Add durable agent isolated-restore receipts."""
from alembic import op
from newsrs.agent_backup_restore_schema import STATEMENTS
revision = '0090_agent_backup_restore'
down_revision = '0089_agent_backup_verify'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_backup_restores LIMIT 1').first():
        raise RuntimeError('Cannot discard agent restore history.')
    op.drop_index('ix_agent_backup_restores_status')
    op.drop_table('agent_backup_restores')
