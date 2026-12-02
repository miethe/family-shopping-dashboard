"""SQL mappings for the family schema, installed by Alembic."""

import sqlalchemy as sa

metadata = sa.MetaData(schema="family")

people = sa.Table(
    "people",
    metadata,
    sa.Column("id", sa.Uuid(), primary_key=True),
)

id_map = sa.Table(
    "id_map",
    metadata,
    # Keep the source ID even if Confetti stops tracking the recipient.
    sa.Column("confetti_person_id", sa.Integer(), primary_key=True, autoincrement=False),
    sa.Column(
        "person_id",
        sa.Uuid(),
        sa.ForeignKey("family.people.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    sa.Column("imported", sa.Boolean(), nullable=False),
)

facts = sa.Table(
    "facts",
    metadata,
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
)

outbox = sa.Table(
    "outbox",
    metadata,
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
)
