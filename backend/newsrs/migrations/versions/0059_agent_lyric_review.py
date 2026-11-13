"""User-controlled, recoverable agent lyric approvals."""
from alembic import op
from newsrs.agent_lyric_review_schema import STATEMENTS
revision = '0059_agent_lyric_review'
down_revision = '0058_agent_playlist_changes'
branch_labels = None
depends_on = None

def upgrade():
    for statement in STATEMENTS:
        op.execute(statement)

def downgrade():
    connection = op.get_bind()
    if (connection.exec_driver_sql('SELECT 1 FROM agent_lyric_review_policy LIMIT 1').first() or
        connection.exec_driver_sql('SELECT 1 FROM agent_lyric_review_requests LIMIT 1').first()):
        raise RuntimeError('Cannot discard agent lyric approval requests or policy.')
    op.drop_index('ix_agent_lyric_review_requests_status')
    op.drop_index('ix_agent_lyric_review_requests_result')
    op.drop_table('agent_lyric_review_requests')
    op.drop_table('agent_lyric_review_policy')
