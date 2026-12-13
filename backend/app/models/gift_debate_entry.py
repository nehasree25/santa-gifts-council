"""One elf's contribution to a saved gift-session debate."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.gift_session import GiftSession


class GiftDebateEntry(Base):
    __tablename__ = "gift_debate_entries"
    __table_args__ = (
        CheckConstraint(
            "elf_type IN ('practical', 'sentimental', 'chaotic')",
            name="ck_gift_debate_entries_elf_type",
        ),
        CheckConstraint(
            "challenged_elf IN ('practical', 'sentimental', 'chaotic')",
            name="ck_gift_debate_entries_challenged_elf",
        ),
        UniqueConstraint(
            "session_id",
            "elf_type",
            name="uq_gift_debate_entries_session_elf",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("gift_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    elf_type: Mapped[str] = mapped_column(String(20), nullable=False)
    defending_gift_id: Mapped[int] = mapped_column(
        ForeignKey("gift_suggestions.id", ondelete="CASCADE"),
        nullable=False,
    )
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    challenged_elf: Mapped[str] = mapped_column(String(20), nullable=False)
    challenge_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    session: Mapped["GiftSession"] = relationship(back_populates="debate_entries")
