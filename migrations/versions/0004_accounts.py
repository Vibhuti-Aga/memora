"""Accounts and expiring sessions. Existing knowledge stays in the original schema."""
from alembic import op
from knowledge_assistant.config import Settings

revision = "0004_accounts"
down_revision = "0003_future_relation_status"
branch_labels = None
depends_on = None


def upgrade():
    schema = Settings().postgres_schema
    op.execute(f'''CREATE TABLE "{schema}".accounts (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), username text UNIQUE NOT NULL,
        salt bytea NOT NULL, password_digest bytea NOT NULL,
        legacy boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now())''')
    op.execute(f'CREATE UNIQUE INDEX one_legacy_owner ON "{schema}".accounts(legacy) WHERE legacy')
    op.execute(f'''CREATE TABLE "{schema}".sessions (
        digest bytea PRIMARY KEY, account_id uuid NOT NULL REFERENCES "{schema}".accounts ON DELETE CASCADE,
        expires_at timestamptz NOT NULL DEFAULT now() + interval '12 hours')''')
    op.execute(f'''CREATE TABLE "{schema}".auth_attempts (
        bucket text PRIMARY KEY, attempts int NOT NULL, since timestamptz NOT NULL)''')
    op.execute(f'''CREATE TABLE "{schema}".relation_catalog (
        name text PRIMARY KEY, description text NOT NULL)''')


def downgrade():
    schema = Settings().postgres_schema
    if op.get_bind().exec_driver_sql(f'SELECT 1 FROM "{schema}".accounts LIMIT 1').first():
        raise RuntimeError("Export and remove accounts before removing authentication.")
    for table in ("relation_catalog", "auth_attempts", "sessions", "accounts"):
        op.drop_table(table, schema=schema)
