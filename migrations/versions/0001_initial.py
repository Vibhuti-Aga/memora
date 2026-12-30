from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from pgvector.sqlalchemy import Vector

from knowledge_assistant.config import Settings

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    settings = Settings()
    schema = settings.postgres_schema
    op.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(f'CREATE EXTENSION IF NOT EXISTS pgcrypto')
    op.create_table(
        "documents",
        sa.Column("id", sa.UUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("doc_type", sa.Text(), nullable=False),
        sa.Column("original_filename", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("metadata", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("graph_sync_status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("graph_synced_at", sa.DateTime(timezone=True)),
        sa.Column("graph_sync_error", sa.Text()),
        schema=schema,
    )
    op.create_check_constraint("documents_sync_status_check", "documents", "graph_sync_status IN ('pending','synced','failed','deleting')", schema=schema)
    op.create_table(
        "chunks",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("document_id", sa.UUID(), sa.ForeignKey(f"{schema}.documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer()),
        sa.Column("heading", sa.Text()),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(settings.embedding_dimension), nullable=False),
        sa.Column("tsv", TSVECTOR(), sa.Computed(f"to_tsvector('{settings.text_search_config}', text)", persisted=True)),
        sa.UniqueConstraint("document_id", "ordinal"),
        schema=schema,
    )
    op.create_index("chunks_embedding_hnsw", "chunks", ["embedding"], schema=schema, postgresql_using="hnsw", postgresql_ops={"embedding": "vector_cosine_ops"})
    op.create_index("chunks_tsv_gin", "chunks", ["tsv"], schema=schema, postgresql_using="gin")
    op.create_table(
        "memory_items",
        sa.Column("id", sa.UUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("source_chunk_ids", sa.ARRAY(sa.UUID()), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema=schema,
    )


def downgrade() -> None:
    schema = Settings().postgres_schema
    op.drop_table("memory_items", schema=schema)
    op.drop_index("chunks_tsv_gin", table_name="chunks", schema=schema)
    op.drop_index("chunks_embedding_hnsw", table_name="chunks", schema=schema)
    op.drop_table("chunks", schema=schema)
    op.drop_table("documents", schema=schema)
