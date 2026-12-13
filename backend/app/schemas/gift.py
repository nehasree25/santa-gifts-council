"""Validated API schemas for gift sessions, suggestions, and selections."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


NonEmptyString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class GiftSessionCreate(BaseModel):
    """Fields required to start a gift recommendation session."""

    browser_session_id: UUID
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

    browser_session_id: UUID
    selected_gift_id: int = Field(gt=0)


class GiftSelectionResponse(BaseModel):
    """A stored gift selection returned to a client."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: int
    selected_gift_id: int
    selected_gift_name: str
    selected_at: datetime


class GiftHistoryItem(BaseModel):
    """A compact session row in anonymous browser history."""

    session_id: int
    recipient_name: str
    relationship: str
    recipient_interests: list[str]
    budget: float
    currency: str
    occasion: str
    created_at: datetime
    number_of_recommendations: int
    selected_gift_id: int | None
    selected_gift_name: str | None
    winning_elf: str | None
    winning_gift_name: str | None


class GiftHistoryResponse(BaseModel):
    """Paginated history for one anonymous browser session."""

    browser_session_id: UUID
    total: int
    items: list[GiftHistoryItem]


class GiftHistoryRecommendation(BaseModel):
    """Persisted gift recommendation with all user-facing details."""

    gift_id: int
    elf_type: str
    gift_name: str
    description: str
    estimated_price: float
    reasoning: str
    matched_interests: list[str] | None
    why_it_is_special: str | None
    image_url: str | None


class GiftHistoryDebateEntry(BaseModel):
    """Persisted statement from an elf's debate round."""

    elf_type: str
    statement: str
    defending_gift: str
    challenged_elf: str
    challenge_reason: str


class GiftHistoryVerdict(BaseModel):
    """Persisted final decision from Santa."""

    winning_elf: str
    winning_gift_id: int
    winning_gift_name: str
    verdict_title: str
    verdict_reasoning: str
    why_this_gift_won: str
    why_other_gifts_were_not_selected: list[dict[str, str]]
    santa_message: str


class GiftHistorySelection(BaseModel):
    """The latest gift selection recorded for a session."""

    selected_gift_id: int
    selected_gift_name: str
    selected_at: datetime


class GiftHistoryDetail(BaseModel):
    """Complete persisted details for one owned gift session."""

    session_id: int
    recipient_name: str
    relationship: str
    recipient_interests: list[str]
    budget: float
    currency: str
    occasion: str
    additional_preferences: str | None
    created_at: datetime
    recommendations: list[GiftHistoryRecommendation]
    debate: list[GiftHistoryDebateEntry]
    santa_verdict: GiftHistoryVerdict | None
    selection: GiftHistorySelection | None
