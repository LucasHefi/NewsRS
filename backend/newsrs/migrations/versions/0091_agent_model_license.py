"""Add user-resolved agent requests for model terms."""
from alembic import op
from newsrs.agent_model_license_schema import STATEMENTS
revision='0091_agent_model_license'
down_revision='0090_agent_backup_restore'
branch_labels=None
depends_on=None

def upgrade():
    for statement in STATEMENTS:op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_model_license_requests LIMIT 1').first():
        raise RuntimeError('Cannot discard model license requests.')
    op.drop_index('ix_agent_model_license_status')
    op.drop_table('agent_model_license_requests')
