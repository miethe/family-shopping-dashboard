"""Create the empty family record schema. Backfill is an explicit CLI operation."""

import sqlalchemy as sa
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import op

revision = "cf04_family_record"
down_revision = "cf03_occurrence_groups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(CreateSchema("family"))
    op.create_table(
        "people",
        sa.Column("id", sa.Uuid(), primary_key=True),
        schema="family",
    )
    op.create_table(
        "id_map",
        sa.Column("confetti_person_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column(
            "person_id",
            sa.Uuid(),
            sa.ForeignKey("family.people.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("imported", sa.Boolean(), nullable=False),
        schema="family",
    )
    op.create_table(
        "facts",
        sa.Column(
            "person_id",
            sa.Uuid(),
            sa.ForeignKey("family.people.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("field", sa.Text(), primary_key=True),
        sa.Column("value", sa.JSON(none_as_null=True)),
        sa.Column("unit", sa.Text()),
        sa.Column("precision", sa.Text()),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("editor", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("audience", sa.Text(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("revision > 0", name="ck_family_fact_revision"),
        sa.CheckConstraint(
            "audience IN ('household', 'person_only')", name="ck_family_fact_audience"
        ),
        schema="family",
    )
    op.create_table(
        "outbox",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "person_id",
            sa.Uuid(),
            sa.ForeignKey("family.people.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("field", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("person_id", "field", "revision", name="uq_family_outbox_revision"),
        schema="family",
    )


def downgrade() -> None:
    for name in ("outbox", "facts", "id_map", "people"):
        op.drop_table(name, schema="family")
    op.execute(DropSchema("family"))
