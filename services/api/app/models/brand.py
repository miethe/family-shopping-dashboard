"""Brand catalog entries."""

from sqlalchemy import Boolean, ForeignKey, String, true
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class Brand(BaseModel):
    __tablename__ = "brands"

    creator_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", name="fk_brands_creator_user_id_users", ondelete="SET NULL")
    )
    shared: Mapped[bool] = mapped_column(Boolean, server_default=true())

    name: Mapped[str] = mapped_column(String(255))
    name_key: Mapped[str] = mapped_column(String(768), unique=True)
    domain: Mapped[str | None] = mapped_column(String(255))
    mark_ref: Mapped[str | None] = mapped_column(String(68))
