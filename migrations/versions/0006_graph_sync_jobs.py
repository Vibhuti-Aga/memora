"""Queue graph synchronization outside document upload requests."""
from alembic import op

from knowledge_assistant.config import Settings

revision = "0006_graph_sync_jobs"
down_revision = "0005_relation_extraction_reviews"
branch_labels = None
depends_on = None


def upgrade() -> None:
    base_schema = Settings().postgres_schema
    op.execute(f'''DO $$
    DECLARE target_schema text;
    BEGIN
      FOR target_schema IN
        SELECT schema_name FROM information_schema.schemata
        WHERE schema_name = '{base_schema}' OR left(schema_name, 2) = 'u_'
      LOOP
        EXECUTE format($sql$
          CREATE TABLE IF NOT EXISTS %I.graph_sync_jobs (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id uuid NOT NULL UNIQUE,
            narrator text,
            status text NOT NULL DEFAULT 'pending',
            attempts integer NOT NULL DEFAULT 0,
            max_attempts integer NOT NULL DEFAULT 5,
            available_at timestamptz NOT NULL DEFAULT now(),
            locked_at timestamptz,
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT graph_sync_jobs_document_fk
              FOREIGN KEY (document_id) REFERENCES %I.documents(id) ON DELETE CASCADE,
            CONSTRAINT graph_sync_jobs_status_check
              CHECK (status IN ('pending','running','completed','failed')),
            CONSTRAINT graph_sync_jobs_attempts_check
              CHECK (attempts >= 0 AND max_attempts > 0)
          )
        $sql$, target_schema, target_schema);
        EXECUTE format('CREATE INDEX IF NOT EXISTS graph_sync_jobs_ready_idx ON %I.graph_sync_jobs (status, available_at, created_at)', target_schema);
      END LOOP;
    END $$''')


def downgrade() -> None:
    base_schema = Settings().postgres_schema
    op.execute(f'''DO $$
    DECLARE target_schema text;
    BEGIN
      FOR target_schema IN
        SELECT schema_name FROM information_schema.schemata
        WHERE schema_name = '{base_schema}' OR left(schema_name, 2) = 'u_'
      LOOP
        EXECUTE format('DROP TABLE IF EXISTS %I.graph_sync_jobs CASCADE', target_schema);
      END LOOP;
    END $$''')
