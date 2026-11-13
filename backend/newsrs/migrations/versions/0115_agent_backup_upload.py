"""Retain resumable agent backup upload receipts."""
from alembic import op
from newsrs.agent_backup_upload_schema import STATEMENTS
revision='0115_agent_backup_upload'
down_revision='0114_agent_backup_cleanup'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_backup_uploads LIMIT 1').first():raise RuntimeError('Cannot discard backup upload receipts.')
    op.drop_table('agent_backup_uploads')
