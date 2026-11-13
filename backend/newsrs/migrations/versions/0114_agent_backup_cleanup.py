"""Retain policy and one-shot backup cleanup outcomes."""
from alembic import op
from newsrs.agent_backup_cleanup_schema import STATEMENTS
revision='0114_agent_backup_cleanup'
down_revision='0113_agent_prompt_edits'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_backup_cleanup_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_backup_cleanup_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard backup cleanup policy or receipts.')
    op.drop_table('agent_backup_cleanup_requests')
    op.drop_table('agent_backup_cleanup_policy')
