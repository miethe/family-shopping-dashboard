"""Add the account flag for Premium gift lookup."""

import sqlalchemy as sa

from alembic import op

revision = "cf07_lookup_premium"
down_revision = "cf06_catalog_marks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("lookup_premium", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("users", "lookup_premium")
