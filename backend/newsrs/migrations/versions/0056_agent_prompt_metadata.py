"""Add durable receipts for agent prompt metadata changes."""
from alembic import op
from newsrs.agent_prompt_metadata_schema import STATEMENTS
revision = '0056_agent_prompt_metadata'
down_revision = '0055_agent_playlist_rules'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS: op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_prompt_metadata_requests LIMIT 1').first():
        raise RuntimeError('Cannot discard agent prompt metadata receipts.')
    if op.get_bind().exec_driver_sql('SELECT 1 FROM prompt_metadata_versions LIMIT 1').first():
        raise RuntimeError('Cannot discard prompt metadata versions.')
    op.drop_table('agent_prompt_metadata_requests')
    op.execute('DROP TRIGGER prompt_metadata_version_changed')
    op.drop_table('prompt_metadata_versions')
