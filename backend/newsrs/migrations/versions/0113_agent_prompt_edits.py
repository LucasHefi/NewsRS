"""Record recoverable prompt edits, including unchanged requests."""
from alembic import op
from newsrs.agent_library_edit_schema import PROMPT_STATEMENTS
revision='0113_agent_prompt_edits'
down_revision='0112_agent_library_edits'
branch_labels=None
depends_on=None

def upgrade():
    for statement in PROMPT_STATEMENTS:op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_prompt_edit_receipts LIMIT 1').first():
        raise RuntimeError('Cannot discard prompt edit receipts.')
    op.drop_table('agent_prompt_edit_receipts')
