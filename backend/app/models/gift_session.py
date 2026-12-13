"""Gift giver input saved for one browser session."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, Float, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship as orm_relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.gift_debate_entry import GiftDebateEntry
    from app.models.gift_selection import GiftSelection
    from app.models.gift_suggestion import GiftSuggestion
    from app.models.santa_verdict import SantaVerdict


class GiftSession(Base):
    __tablename__ = "gift_sessions"
    __table_args__ = (
        CheckConstraint("budget > 0", name="ck_gift_sessions_budget_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    browser_session_id: Mapped[str] = mapped_column(
        String(255), nullable=False, index=True
    )
    recipient_name: Mapped[str] = mapped_column(String(255), nullable=False)
    relationship: Mapped[str] = mapped_column(String(100), nullable=False)
    recipient_interests: Mapped[str] = mapped_column(Text, nullable=False)
    budget: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    occasion: Mapped[str] = mapped_column(String(100), nullable=False)
    additional_preferences: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    suggestions: Mapped[list["GiftSuggestion"]] = orm_relationship(
        back_populates="session",
        cascade="all, delete-orphan",
    )
    selections: Mapped[list["GiftSelection"]] = orm_relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        foreign_keys="GiftSelection.session_id",
    )
    debate_entries: Mapped[list["GiftDebateEntry"]] = orm_relationship(
        back_populates="session",
        cascade="all, delete-orphan",
    )
    santa_verdict: Mapped["SantaVerdict | None"] = orm_relationship(
        back_populates="session",
        cascade="all, delete-orphan",
    )
