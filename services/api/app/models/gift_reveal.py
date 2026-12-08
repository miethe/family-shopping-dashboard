"""An explicit disclosure of one gift to one recipient."""

from sqlalchemy import ForeignKey, false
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
