"""Durable idempotency keys and compensation state for gifting actions."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import TimestampMixin


class GiftingActionReceipt(TimestampMixin, Base):
    __tablename__ = "gifting_action_receipts"
    __table_args__ = (UniqueConstraint("actor_id", "request_id", name="uq_gifting_action_request"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    request_id: Mapped[UUID]
    action_type: Mapped[str] = mapped_column(String(32))
    confirmation_digest: Mapped[str] = mapped_column(String(64))
    # Keep the original identity after undo removes the created entities.
    occurrence_id: Mapped[int]
    person_id: Mapped[int]
    gift_id: Mapped[int | None]
    placement_id: Mapped[int | None]
    previous: Mapped[dict | None] = mapped_column(JSON)
    applied_revision: Mapped[str] = mapped_column(String(64))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
