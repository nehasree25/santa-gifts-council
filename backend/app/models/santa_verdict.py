"""Santa's final decision for one gift session."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    ForeignKey,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.gift_session import GiftSession


class SantaVerdict(Base):
    __tablename__ = "santa_verdicts"
    __table_args__ = (
        UniqueConstraint("session_id", name="uq_santa_verdicts_session"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("gift_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    winning_gift_id: Mapped[int] = mapped_column(
        ForeignKey("gift_suggestions.id", ondelete="CASCADE"),
        nullable=False,
    )
    winning_elf: Mapped[str] = mapped_column(String(20), nullable=False)
    winning_gift_name: Mapped[str] = mapped_column(String(255), nullable=False)
    verdict_title: Mapped[str] = mapped_column(String(255), nullable=False)
    verdict_reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    why_this_gift_won: Mapped[str] = mapped_column(Text, nullable=False)
    why_other_gifts_were_not_selected: Mapped[list[dict[str, str]]] = mapped_column(
        JSON,
        nullable=False,
    )
    santa_message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    session: Mapped["GiftSession"] = relationship(back_populates="santa_verdict")
