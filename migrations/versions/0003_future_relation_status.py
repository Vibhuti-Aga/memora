"""Allow clearly future-dated relation assertions."""
from alembic import op

from knowledge_assistant.config import Settings

revision = "0003_future_relation_status"
down_revision = "0002_temporal_facts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    schema = Settings().postgres_schema
    op.drop_constraint("relation_temporal_status_check", "relation_assertions", schema=schema)
    op.create_check_constraint(
        "relation_temporal_status_check", "relation_assertions",
        "temporal_status IN ('current','historical','future','uncertain','not_applicable')", schema=schema,
    )


def downgrade() -> None:
    schema = Settings().postgres_schema
    op.execute(f'UPDATE "{schema}".relation_assertions SET temporal_status=\'uncertain\' WHERE temporal_status=\'future\'')
    op.drop_constraint("relation_temporal_status_check", "relation_assertions", schema=schema)
    op.create_check_constraint(
        "relation_temporal_status_check", "relation_assertions",
        "temporal_status IN ('current','historical','uncertain','not_applicable')", schema=schema,
    )
