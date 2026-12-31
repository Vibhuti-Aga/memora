"""Account-specific note scans, task history and encrypted Calendar grants."""
from alembic import op
from knowledge_assistant.config import Settings

revision = "0008_reminders"
down_revision = "0007_display_name"
branch_labels = depends_on = None


def schemas(base):
    yield base
    for uid, in op.get_bind().exec_driver_sql(f'SELECT id FROM "{base}".accounts WHERE NOT legacy'):
        yield "u_" + uid.hex


def upgrade():
    base = Settings().postgres_schema
    op.execute(f'''ALTER TABLE "{base}".accounts ADD calendar_token bytea,
        ADD calendar_state text UNIQUE, ADD calendar_expiry timestamptz''')
    for schema in schemas(base):
        op.execute(f'ALTER TABLE "{schema}".documents ADD reminder_scan text')
        op.execute(f'''CREATE TABLE "{schema}".reminders (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(), title text NOT NULL,
            status text NOT NULL, due text, history jsonb NOT NULL,
            updated timestamptz NOT NULL DEFAULT now(), event_id text, scheduled text
        )''')


def downgrade():
    base = Settings().postgres_schema
    for schema in schemas(base):
        op.execute(f'DROP TABLE "{schema}".reminders')
        op.execute(f'ALTER TABLE "{schema}".documents DROP reminder_scan')
    op.execute(f'''ALTER TABLE "{base}".accounts DROP calendar_token,
        DROP calendar_state, DROP calendar_expiry''')
