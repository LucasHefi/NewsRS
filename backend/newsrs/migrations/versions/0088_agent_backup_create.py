"""Add durable agent backup creation receipts."""
from alembic import op
from newsrs.agent_backup_create_schema import STATEMENTS

revision = '0088_agent_backup_create'
down_revision = '0087_agent_vst3_preview'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS: op.execute(statement)


def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_backup_creations LIMIT 1').first():
        raise RuntimeError('Cannot discard agent backup creation history.')
    op.drop_index('ix_agent_backup_creations_status')
    op.drop_table('agent_backup_creations')
