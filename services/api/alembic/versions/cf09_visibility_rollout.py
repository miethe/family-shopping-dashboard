"""Preserve historic disclosures and add account and catalog provenance."""

import sqlalchemy as sa

from alembic import op

revision = "cf09_visibility_rollout"
down_revision = "cf08_verified_viewers"
branch_labels = None
depends_on = None


def add_account_reference(batch, table: str, field: str) -> None:
    batch.add_column(sa.Column(field, sa.Integer()))
    batch.create_foreign_key(
        f"fk_{table}_{field}_users", "users", [field], ["id"], ondelete="SET NULL"
    )


def upgrade() -> None:
    with op.batch_alter_table("gifts") as batch:
        add_account_reference(batch, "gifts", "creator_user_id")
        batch.add_column(sa.Column("creator_wish", sa.JSON()))
        batch.add_column(sa.Column(
            "legacy_reveal_candidate", sa.Boolean(), nullable=False, server_default=sa.false()
        ))
    with op.batch_alter_table("list_items") as batch:
        batch.add_column(sa.Column("creator_wish", sa.JSON()))
        batch.add_column(sa.Column(
            "is_creator_wish", sa.Boolean(), nullable=False, server_default=sa.false()
        ))
        batch.drop_constraint("uq_list_items_gift_list", type_="unique")
        batch.create_unique_constraint(
            "uq_list_items_gift_list_kind", ["gift_id", "list_id", "is_creator_wish"]
        )
    for table, usage in (
        ("brands", "SELECT 1 FROM gifts WHERE gifts.brand_id = brands.id"),
        ("stores", "SELECT 1 FROM gift_stores WHERE gift_stores.store_id = stores.id"),
    ):
        with op.batch_alter_table(table) as batch:
            add_account_reference(batch, table, "creator_user_id")
            batch.add_column(sa.Column("shared", sa.Boolean(), nullable=False, server_default=sa.true()))
        op.execute(f"UPDATE {table} SET shared = false WHERE EXISTS ({usage})")

    op.add_column(
        "lists",
        sa.Column("generated_for_gift", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "gift_purchase_accounts",
        sa.Column("gift_id", sa.Integer(), sa.ForeignKey("gifts.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  primary_key=True),
    )
    # The legacy list-item assignee is the account designated to make the purchase.
    op.execute("""
        INSERT INTO gift_purchase_accounts (gift_id, user_id)
        SELECT DISTINCT gift_id, assigned_to FROM list_items
        WHERE assigned_to IS NOT NULL AND status IN ('purchased', 'received')
    """)
    op.create_table(
        "gift_recipient_holds",
        sa.Column("gift_id", sa.Integer(), sa.ForeignKey("gifts.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"),
                  primary_key=True),
    )
    op.add_column(
        "gift_reveals",
        sa.Column("legacy_backfill", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    gifts = sa.table("gifts", sa.column("extra_data", sa.JSON()), sa.column("status"),
                     sa.column("id"), sa.column("legacy_reveal_candidate", sa.Boolean()))
    placements = sa.table("occurrence_gifts", sa.column("gift_id"))
    standalone = sa.select(gifts.c.id).where(
        sa.func.coalesce(
            gifts.c.extra_data["_status_before_holiday_sync"].as_string(),
            sa.cast(gifts.c.status, sa.String()),
        ) == "received",
        ~sa.select(1).where(placements.c.gift_id == gifts.c.id).exists(),
    )
    # Received can also mean in hand. Keep these rows for owner review.
    op.execute(sa.update(gifts).where(gifts.c.id.in_(standalone)).values(
        legacy_reveal_candidate=True
    ))
    op.execute("""
        INSERT INTO gift_reveals (gift_id, person_id, legacy_backfill)
        SELECT DISTINCT p.gift_id, e.person_id, true FROM occurrence_gifts p
        JOIN recipient_envelopes e ON e.id = p.envelope_id
        WHERE p.phase = 'given' AND NOT EXISTS (
            SELECT 1 FROM gift_reveals r WHERE r.gift_id = p.gift_id AND r.person_id = e.person_id
        )
    """)


def downgrade() -> None:
    op.execute("DELETE FROM gift_reveals WHERE legacy_backfill = true")
    op.drop_column("gift_reveals", "legacy_backfill")
    op.drop_table("gift_recipient_holds")
    op.drop_table("gift_purchase_accounts")
    op.drop_column("lists", "generated_for_gift")
    # The previous schema has one slot. Keep the shared entry when both slots exist.
    op.execute("""
        DELETE FROM list_items WHERE is_creator_wish = true AND EXISTS (
            SELECT 1 FROM list_items AS shared
            WHERE shared.is_creator_wish = false AND shared.gift_id = list_items.gift_id
                  AND shared.list_id = list_items.list_id
        )
    """)
    with op.batch_alter_table("list_items") as batch:
        batch.drop_constraint("uq_list_items_gift_list_kind", type_="unique")
        batch.create_unique_constraint("uq_list_items_gift_list", ["gift_id", "list_id"])
        batch.drop_column("creator_wish")
        batch.drop_column("is_creator_wish")
    for table, fields in (
        ("stores", ("creator_user_id",)),
        ("brands", ("creator_user_id",)),
        ("gifts", ("creator_user_id",)),
    ):
        with op.batch_alter_table(table) as batch:
            for field in fields:
                batch.drop_constraint(f"fk_{table}_{field}_users", type_="foreignkey")
                batch.drop_column(field)
            if table == "gifts":
                batch.drop_column("creator_wish")
                batch.drop_column("legacy_reveal_candidate")
            else:
                batch.drop_column("shared")
