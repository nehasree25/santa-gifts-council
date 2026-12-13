"""Validated API schemas for gift sessions, suggestions, and selections."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


NonEmptyString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class GiftSessionCreate(BaseModel):
    """Fields required to start a gift recommendation session."""

    browser_session_id: NonEmptyString
    recipient_name: NonEmptyString
    relationship: NonEmptyString
    recipient_interests: NonEmptyString
    budget: float = Field(gt=0)
    currency: NonEmptyString
    occasion: NonEmptyString
    additional_preferences: str | None = None


class GiftSessionResponse(BaseModel):
    """Gift session fields returned to a client."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    browser_session_id: str
    recipient_name: str
    relationship: str
    recipient_interests: str
    budget: float
    currency: str
    occasion: str
    additional_preferences: str | None
    created_at: datetime


class GiftSuggestionResponse(BaseModel):
    """A stored gift suggestion returned to a client."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: int
    elf_type: str
    gift_name: str
    description: str
    estimated_price: float
    reasoning: str
    created_at: datetime


class GiftSelectionRequest(BaseModel):
    """The ID of the suggested gift chosen by the client."""

    selected_gift_id: int = Field(gt=0)


class GiftSelectionResponse(BaseModel):
    """A stored gift selection returned to a client."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: int
    selected_gift_id: int
    selected_at: datetime
