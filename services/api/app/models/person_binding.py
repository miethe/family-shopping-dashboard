"""Explicit one-to-one account and recipient links."""

from sqlalchemy import ForeignKey, false
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class PersonBinding(Base):
    __tablename__ = "person_bindings"

    verified: Mapped[bool] = mapped_column(default=False, server_default=false())

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[int] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE"), unique=True
    )
