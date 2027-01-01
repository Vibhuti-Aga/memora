"""Stage original files until S3 confirms the upload."""
from alembic import op
from knowledge_assistant.config import Settings

revision = "0010_originals"
down_revision = "0009_graph_outbox"
branch_labels = depends_on = None


def schemas():
    base = Settings().postgres_schema
    yield base
    for uid, in op.get_bind().exec_driver_sql(f'SELECT id FROM "{base}".accounts WHERE NOT legacy'):
        yield "u_" + uid.hex


def upgrade():
    for schema in schemas():
        op.execute(f'ALTER TABLE "{schema}".documents ADD original_bucket text, ADD original_bytes bytea')


def downgrade():
    for schema in schemas():
        op.execute(f'ALTER TABLE "{schema}".documents DROP COLUMN original_bucket, DROP COLUMN original_bytes')
