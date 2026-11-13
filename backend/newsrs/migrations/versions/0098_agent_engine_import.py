"""Add recoverable requests to import a pinned local engine."""
from alembic import op
from newsrs.agent_engine_import_schema import STATEMENTS

revision='0098_agent_engine_import'
down_revision='0097_model_partial_discard'
branch_labels=None
depends_on=None


def upgrade():
    for statement in STATEMENTS:op.execute(statement)


def downgrade():
    connection=op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_engine_import_requests LIMIT 1').first()
            or connection.exec_driver_sql('SELECT 1 FROM agent_engine_import_policy LIMIT 1').first()):
        raise RuntimeError('Cannot discard engine import requests or policy.')
    op.drop_index('ix_agent_engine_import_status')
    op.drop_table('agent_engine_import_requests')
    op.drop_table('agent_engine_import_policy')
