"""Store an optional preferred name independently of the login username."""
from alembic import op
import sqlalchemy as sa

from knowledge_assistant.config import Settings

revision = "0007_display_name"
down_revision = "0006_graph_sync_jobs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("accounts", sa.Column("display_name", sa.String(100)), schema=Settings().postgres_schema)


def downgrade():
    op.drop_column("accounts", "display_name", schema=Settings().postgres_schema)
