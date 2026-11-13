"""Add durable agent backup verification receipts."""
from alembic import op
from newsrs.agent_backup_verify_schema import STATEMENTS
revision = '0089_agent_backup_verify'
down_revision = '0088_agent_backup_create'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_backup_verifications LIMIT 1').first():
        raise RuntimeError('Cannot discard agent backup verification history.')
    op.drop_index('ix_agent_backup_verifications_status')
    op.drop_table('agent_backup_verifications')
