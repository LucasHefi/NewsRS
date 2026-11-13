"""Add durable agent visual import receipts."""
from alembic import op
from newsrs.agent_visual_import_schema import STATEMENTS
revision = '0081_agent_visual_import'
down_revision = '0080_agent_music_start'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)

def downgrade():
    if op.get_bind().exec_driver_sql('SELECT 1 FROM agent_visual_imports LIMIT 1').first():
        raise RuntimeError('Cannot discard visual import history.')
    op.drop_index('ix_agent_visual_import_status')
    op.drop_table('agent_visual_imports')
