"""Store relation candidates that could not be bound unambiguously."""
from alembic import op

from knowledge_assistant.config import Settings

revision = "0005_relation_extraction_reviews"
down_revision = "0004_accounts"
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
          CREATE TABLE IF NOT EXISTS %I.relation_extraction_reviews (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id uuid NOT NULL,
            evidence_chunk_id uuid NOT NULL,
            source_name text NOT NULL,
            target_name text NOT NULL,
            relation_type text NOT NULL,
            relation_description text NOT NULL,
            quote text NOT NULL,
            temporal_status text NOT NULL,
            valid_from date,
            valid_to date,
            source_candidates text[] NOT NULL DEFAULT '{{}}',
            target_candidates text[] NOT NULL DEFAULT '{{}}',
            chosen_source_entity_id text,
            chosen_target_entity_id text,
            review_reason text NOT NULL,
            review_status text NOT NULL DEFAULT 'pending',
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT relation_extraction_review_document_fk
              FOREIGN KEY (document_id) REFERENCES %I.documents(id) ON DELETE CASCADE,
            CONSTRAINT relation_extraction_review_chunk_fk
              FOREIGN KEY (evidence_chunk_id) REFERENCES %I.chunks(id) ON DELETE CASCADE,
            CONSTRAINT relation_extraction_review_temporal_check
              CHECK (temporal_status IN ('current','historical','future','uncertain','not_applicable')),
            CONSTRAINT relation_extraction_review_status_check
              CHECK (review_status IN ('pending','accepted','rejected'))
          )
        $sql$, target_schema, target_schema, target_schema);
        EXECUTE format('CREATE INDEX IF NOT EXISTS relation_extraction_reviews_pending_idx ON %I.relation_extraction_reviews (review_status, created_at)', target_schema);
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
        EXECUTE format('DROP TABLE IF EXISTS %I.relation_extraction_reviews CASCADE', target_schema);
      END LOOP;
    END $$''')
