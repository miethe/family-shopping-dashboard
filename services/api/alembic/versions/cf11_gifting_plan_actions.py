"""Store compensation state for reviewed planning and purchase updates.

Revision ID: cf11_gifting_plan_actions
Revises: cf10_gifting_action_receipts
"""

import sqlalchemy as sa

from alembic import op

revision = "cf11_gifting_plan_actions"
down_revision = "cf10_gifting_action_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("gifting_action_receipts") as batch:
        batch.alter_column("gift_id", existing_type=sa.Integer(), nullable=True)
        batch.alter_column("placement_id", existing_type=sa.Integer(), nullable=True)
        batch.add_column(sa.Column("previous", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.execute(
        "DELETE FROM gifting_action_receipts "
        "WHERE action_type NOT IN ('record_purchase', 'save_idea')"
    )
    with op.batch_alter_table("gifting_action_receipts") as batch:
        batch.drop_column("previous")
        batch.alter_column("placement_id", existing_type=sa.Integer(), nullable=False)
        batch.alter_column("gift_id", existing_type=sa.Integer(), nullable=False)
