"""Reusable Pollinations image URLs keyed by normalized gift details."""

from datetime import datetime

from sqlalchemy import DateTime, Index, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database.connection import Base


class GiftImageCache(Base):
    __tablename__ = "gift_image_cache"
    __table_args__ = (
        UniqueConstraint("cache_key", name="uq_gift_image_cache_cache_key"),
        Index(
            "ix_gift_image_cache_normalized_gift_name",
            "normalized_gift_name",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    cache_key: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_gift_name: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_description: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
