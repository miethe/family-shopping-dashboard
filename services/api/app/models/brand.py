"""Brand catalog entries."""

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class Brand(BaseModel):
    __tablename__ = "brands"

    name: Mapped[str] = mapped_column(String(255))
    name_key: Mapped[str] = mapped_column(String(768), unique=True)
    domain: Mapped[str | None] = mapped_column(String(255))
    mark_ref: Mapped[str | None] = mapped_column(String(68))
