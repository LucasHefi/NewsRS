"""Persist recoverable agent music-job cancellation receipts."""
from alembic import op
from newsrs.agent_job_cancellation_schema import STATEMENTS

revision = '0107_agent_job_cancellations'
down_revision = '0106_agent_prompt_creation'
branch_labels = None
depends_on = None


def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_job_cancellations LIMIT 1').first():
        raise RuntimeError('Cannot discard agent job cancellation receipts.')
    op.execute('DROP TRIGGER agent_job_cancellations_no_update')
    op.execute('DROP TRIGGER agent_job_cancellations_no_delete')
    op.drop_table('agent_job_cancellations')
