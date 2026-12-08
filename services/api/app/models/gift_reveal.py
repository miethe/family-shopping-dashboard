"""An explicit disclosure of one gift to one recipient."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, false, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class GiftReveal(Base):
    __tablename__ = "gift_reveals"

    legacy_backfill: Mapped[bool] = mapped_column(server_default=false())

    gift_id: Mapped[int] = mapped_column(ForeignKey("gifts.id", ondelete="CASCADE"), primary_key=True)
    person_id: Mapped[int] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE"), primary_key=True
    )


class GiftRevealKeep(Base):
    """The owner reviewed a legacy reveal candidate and kept it hidden."""

    __tablename__ = "gift_reveal_keeps"

    gift_id: Mapped[int] = mapped_column(ForeignKey("gifts.id", ondelete="CASCADE"), primary_key=True)
    person_id: Mapped[int] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE"), primary_key=True
    )


class LegacyRevealReview(Base):
    """Owner audit of legacy reveal decisions.

    Deliberately separate from ``activity_logs``: its key sequence and rows are never served
    to household members, so a decision cannot shift ids or gaps in anyone's feed.
    """

    __tablename__ = "legacy_reveal_reviews"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('reveal', 'keep_hidden')", name="ck_legacy_reveal_reviews_decision"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    gift_id: Mapped[int] = mapped_column(
        ForeignKey("gifts.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decision: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class GiftPurchaseAccount(Base):
    """Accounts that recorded a purchase through an authorized gift write."""

    __tablename__ = "gift_purchase_accounts"

    gift_id: Mapped[int] = mapped_column(ForeignKey("gifts.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)


class GiftRecipientHold(Base):
    """Keep a surprise protected after its originating wishlist link is removed."""

    __tablename__ = "gift_recipient_holds"

    gift_id: Mapped[int] = mapped_column(ForeignKey("gifts.id", ondelete="CASCADE"), primary_key=True)
    person_id: Mapped[int] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE"), primary_key=True
    )
