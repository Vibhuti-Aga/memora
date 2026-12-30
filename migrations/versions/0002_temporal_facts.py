"""Persist temporal relation assertions and chunk metadata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from knowledge_assistant.config import Settings

revision = "0002_temporal_facts"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    schema = Settings().postgres_schema
    op.add_column("chunks", sa.Column("metadata", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")), schema=schema)
    op.create_table(
        "relation_assertions",
        sa.Column("id", sa.UUID(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("document_id", sa.UUID(), sa.ForeignKey(f"{schema}.documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("evidence_chunk_id", sa.UUID(), sa.ForeignKey(f"{schema}.chunks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_entity_id", sa.Text(), nullable=False),
        sa.Column("target_entity_id", sa.Text(), nullable=False),
        sa.Column("relation_type", sa.Text(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("temporal_status", sa.Text(), nullable=False),
        sa.Column("valid_from", sa.Date()),
        sa.Column("valid_to", sa.Date()),
        sa.Column("review_status", sa.Text(), nullable=False, server_default="accepted"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema=schema,
    )
    op.create_check_constraint("relation_temporal_status_check", "relation_assertions",
        "temporal_status IN ('current','historical','uncertain','not_applicable')", schema=schema)
    op.create_check_constraint("relation_review_status_check", "relation_assertions",
        "review_status IN ('accepted','pending','rejected')", schema=schema)
    op.create_index("relation_assertions_review_idx", "relation_assertions", ["review_status", "created_at"], schema=schema)
    op.create_index("relation_assertions_identity_idx", "relation_assertions",
        ["document_id", "evidence_chunk_id", "source_entity_id", "target_entity_id", "relation_type", "quote"],
        unique=True, schema=schema)


def downgrade() -> None:
    schema = Settings().postgres_schema
    op.drop_index("relation_assertions_identity_idx", table_name="relation_assertions", schema=schema)
    op.drop_index("relation_assertions_review_idx", table_name="relation_assertions", schema=schema)
    op.drop_table("relation_assertions", schema=schema)
    op.drop_column("chunks", "metadata", schema=schema)
