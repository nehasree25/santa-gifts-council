"""The gift chosen from a session's recommendations."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base

if TYPE_CHECKING:
    from app.models.gift_session import GiftSession
    from app.models.gift_suggestion import GiftSuggestion


class GiftSelection(Base):
    __tablename__ = "gift_selections"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "selected_gift_id"],
            ["gift_suggestions.session_id", "gift_suggestions.id"],
            name="fk_gift_selections_gift_from_same_session",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("gift_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    selected_gift_id: Mapped[int] = mapped_column(
        ForeignKey("gift_suggestions.id", ondelete="CASCADE"),
        nullable=False,
    )
    selected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    session: Mapped["GiftSession"] = relationship(
        back_populates="selections",
        foreign_keys=[session_id],
    )
    suggestion: Mapped["GiftSuggestion"] = relationship(
        back_populates="selections",
        foreign_keys=[selected_gift_id],
    )
