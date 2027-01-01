"""Track SQS publication separately from processing attempts."""
from alembic import op
from knowledge_assistant.config import Settings

revision = "0009_graph_outbox"
down_revision = "0008_reminders"
branch_labels = depends_on = None


def schemas():
    base = Settings().postgres_schema
    yield base
    for uid, in op.get_bind().exec_driver_sql(f'SELECT id FROM "{base}".accounts WHERE NOT legacy'):
        yield "u_" + uid.hex


def upgrade():
    for schema in schemas():
        op.execute(f'ALTER TABLE "{schema}".graph_sync_jobs ADD published_at timestamptz')


def downgrade():
    for schema in schemas():
        op.execute(f'ALTER TABLE "{schema}".graph_sync_jobs DROP COLUMN published_at')
