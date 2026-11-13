"""Retain one-shot music work-link cleanup requests."""
from alembic import op
from newsrs.agent_work_link_cleanup_schema import STATEMENTS
revision='0116_agent_work_link_cleanup'
down_revision='0115_agent_backup_upload'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    db=op.get_bind()
    if db.exec_driver_sql('SELECT 1 FROM agent_work_link_cleanup_requests LIMIT 1').first() or db.exec_driver_sql('SELECT 1 FROM agent_work_link_cleanup_policy LIMIT 1').first():
        raise RuntimeError('Cannot discard work-link cleanup policy or receipts.')
    op.drop_table('agent_work_link_cleanup_requests')
    op.drop_table('agent_work_link_cleanup_policy')
