"""A gift recommendation produced for a gift session."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.gift_selection import GiftSelection
    from app.models.gift_session import GiftSession


class GiftSuggestion(Base):
    __tablename__ = "gift_suggestions"
    __table_args__ = (
        CheckConstraint(
            "elf_type IN ('practical', 'sentimental', 'chaotic')",
            name="ck_gift_suggestions_elf_type",
        ),
        CheckConstraint(
            "estimated_price >= 0",
            name="ck_gift_suggestions_price_nonnegative",
        ),
        UniqueConstraint(
            "session_id",
            "id",
            name="uq_gift_suggestions_session_and_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("gift_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    elf_type: Mapped[str] = mapped_column(String(20), nullable=False)
    gift_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_price: Mapped[float] = mapped_column(Float, nullable=False)
    reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    matched_interests: Mapped[str | None] = mapped_column(Text, nullable=True)
    why_it_is_special: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    session: Mapped["GiftSession"] = relationship(back_populates="suggestions")
    selections: Mapped[list["GiftSelection"]] = relationship(
        back_populates="suggestion",
        foreign_keys="GiftSelection.selected_gift_id",
    )
