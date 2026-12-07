"""Hashed, revocable pairings for the local gifting agent."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class GiftingAgentPairing(Base):
    __tablename__ = "gifting_agent_pairings"

    credential_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Pending rows have a code, approved rows have a viewer, and withdrawn rows
    # retain only their credential digest and expiry to prevent credential reuse.
    code_digest: Mapped[str | None] = mapped_column(String(64), unique=True)
    viewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
