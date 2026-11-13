"""Persist recoverable agent prompt creation receipts."""
from alembic import op
from newsrs.agent_prompt_creation_schema import STATEMENTS
revision='0106_agent_prompt_creation'
down_revision='0105_agent_stream_edits'
branch_labels=None
depends_on=None
def upgrade():
    for statement in STATEMENTS:op.execute(statement)
def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_prompt_creations LIMIT 1').first():
        raise RuntimeError('Cannot discard agent prompt creation receipts.')
    op.execute('DROP TRIGGER agent_prompt_creations_no_update')
    op.execute('DROP TRIGGER agent_prompt_creations_no_delete')
    op.drop_table('agent_prompt_creations')
