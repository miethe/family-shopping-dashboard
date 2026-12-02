"""Add event-specific recipient groups and memberships."""

import sqlalchemy as sa

from alembic import op

revision = "cf03_occurrence_groups"
down_revision = "cf02_wrapped_phase"
branch_labels = None
depends_on = None


def _base_columns():
    return (
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def upgrade() -> None:
    op.create_table(
        "occurrence_groups",
        *_base_columns(),
        sa.Column(
            "occurrence_id",
            sa.Integer(),
            sa.ForeignKey("occurrences.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("name_key", sa.String(300), nullable=False),
        sa.Column("shape", sa.String(20), nullable=False),
        sa.Column("count_target", sa.Integer()),
        sa.Column("money_target", sa.Numeric(10, 2)),
        sa.UniqueConstraint("occurrence_id", "name_key", name="uq_occurrence_group_name"),
        sa.CheckConstraint(
            "shape IN ('per_person', 'shared_pot', 'exchange')", name="ck_occurrence_group_shape"
        ),
        sa.CheckConstraint("count_target >= 0", name="ck_occurrence_group_count"),
        sa.CheckConstraint("money_target >= 0", name="ck_occurrence_group_money"),
    )
    op.create_table(
        "occurrence_group_members",
        *_base_columns(),
        sa.Column(
            "group_id",
            sa.Integer(),
            sa.ForeignKey("occurrence_groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "person_id",
            sa.Integer(),
            sa.ForeignKey("persons.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint("group_id", "person_id", name="uq_occurrence_group_member"),
    )


def downgrade() -> None:
    op.drop_table("occurrence_group_members")
    op.drop_table("occurrence_groups")
