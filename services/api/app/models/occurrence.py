"""Dated event history and recipient envelopes, separate from evergreen gift ideas."""

import secrets
from datetime import date
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class Occurrence(BaseModel):
    __tablename__ = "occurrences"
    occasion_id: Mapped[int] = mapped_column(ForeignKey("occasions.id"), index=True)
    date: Mapped[date] = mapped_column(Date)
    budget_total: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    closed: Mapped[bool] = mapped_column(default=False, server_default="false")
    __table_args__ = (
        UniqueConstraint("occasion_id", "date", name="uq_occurrence_date"),
        CheckConstraint("budget_total >= 0", name="ck_occurrence_budget"),
    )


def new_envelope_public_id() -> str:
    """Random, non-sequential handle; never derived from the row or its creation order."""
    return secrets.token_urlsafe(16)


def envelope_public_id_factory(_context) -> str:
    """Production handle source; it ignores the row. Resolved per insert (see below)."""
    return new_envelope_public_id()


def _envelope_public_id_default(context) -> str:
    # Looked up by name at every insert so a test can bind handles to a row's visible identity
    # (isolated with/without-hidden comparisons); SQLAlchemy caches the column default itself.
    return envelope_public_id_factory(context)


class RecipientEnvelope(BaseModel):
    __tablename__ = "recipient_envelopes"
    occurrence_id: Mapped[int] = mapped_column(ForeignKey("occurrences.id"), index=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id"), index=True)
    planned: Mapped[bool] = mapped_column(default=False, server_default=false())
    money_allowance: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    count_allowance: Mapped[int | None] = mapped_column(Integer)
    # The only envelope identifier a viewer ever sees. The integer primary key is a global
    # sequence, so its order would reveal when hidden envelopes were created.
    public_id: Mapped[str] = mapped_column(String(32), default=_envelope_public_id_default)
    __table_args__ = (
        UniqueConstraint("occurrence_id", "person_id", name="uq_envelope_person"),
        UniqueConstraint("public_id", name="uq_envelope_public_id"),
        CheckConstraint("money_allowance >= 0", name="ck_envelope_money"),
        CheckConstraint("count_allowance >= 0", name="ck_envelope_count"),
    )


class OccurrenceGift(BaseModel):
    __tablename__ = "occurrence_gifts"
    envelope_id: Mapped[int] = mapped_column(ForeignKey("recipient_envelopes.id"), index=True)
    gift_id: Mapped[int] = mapped_column(ForeignKey("gifts.id"), index=True)
    phase: Mapped[str] = mapped_column(
        String(20), default="considering", server_default="considering"
    )
    quantity: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # Preserve provenance when migrating existing list-specific prices/statuses.
    source_list_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("list_items.id", ondelete="SET NULL")
    )
    __table_args__ = (
        UniqueConstraint("envelope_id", "gift_id", name="uq_envelope_gift"),
        CheckConstraint(
            "phase IN ('considering', 'bought', 'in_hand', 'wrapped', 'given')",
            name="ck_occurrence_phase",
        ),
        CheckConstraint("quantity > 0", name="ck_occurrence_quantity"),
        CheckConstraint("unit_price >= 0", name="ck_occurrence_price"),
    )


class OccurrenceGroup(BaseModel):
    __tablename__ = "occurrence_groups"
    occurrence_id: Mapped[int] = mapped_column(ForeignKey("occurrences.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    name_key: Mapped[str] = mapped_column(String(300))
    shape: Mapped[str] = mapped_column(String(20))
    count_target: Mapped[int | None] = mapped_column(Integer)
    money_target: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    __table_args__ = (
        UniqueConstraint("occurrence_id", "name_key", name="uq_occurrence_group_name"),
        CheckConstraint(
            "shape IN ('per_person', 'shared_pot', 'exchange')",
            name="ck_occurrence_group_shape",
        ),
        CheckConstraint("count_target >= 0", name="ck_occurrence_group_count"),
        CheckConstraint("money_target >= 0", name="ck_occurrence_group_money"),
    )


class OccurrenceGroupMember(BaseModel):
    __tablename__ = "occurrence_group_members"
    group_id: Mapped[int] = mapped_column(ForeignKey("occurrence_groups.id", ondelete="CASCADE"))
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    __table_args__ = (UniqueConstraint("group_id", "person_id", name="uq_occurrence_group_member"),)
