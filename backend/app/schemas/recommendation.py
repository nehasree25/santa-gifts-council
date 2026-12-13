"""Validated API input and output models for gift recommendations."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


NonEmptyString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
ElfType = Literal["practical", "sentimental", "chaotic"]


class RecommendationRequest(BaseModel):
    """Recipient and gift-giver details shared with all three elves."""

    model_config = ConfigDict(str_strip_whitespace=True)

    recipient_name: NonEmptyString
    relationship: NonEmptyString
    recipient_interests: list[NonEmptyString] = Field(min_length=1)
    budget: float = Field(gt=0, allow_inf_nan=False)
    currency: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10)
    ]
    occasion: NonEmptyString
    additional_preferences: str | None = None
    browser_session_id: Annotated[
        str | None,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=255,
        ),
    ] = None


class ElfRecommendationContent(BaseModel):
    """The six fields requested from the model, without a model-generated elf ID."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    gift_name: NonEmptyString
    description: NonEmptyString
    estimated_price: float = Field(ge=0, allow_inf_nan=False)
    reasoning: NonEmptyString
    matched_interests: list[NonEmptyString] = Field(min_length=1)
    why_it_is_special: NonEmptyString


class GiftRecommendation(ElfRecommendationContent):
    """A validated recommendation tagged with its backend-assigned elf type."""

    elf_type: ElfType
    image_url: str | None = None


class RecipientSummary(BaseModel):
    """Recipient context returned with the debate and verdict."""

    recipient_name: NonEmptyString
    relationship: NonEmptyString
    recipient_interests: list[NonEmptyString]
    budget: float = Field(gt=0, allow_inf_nan=False)
    currency: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10)
    ]
    occasion: NonEmptyString
    additional_preferences: str | None = None


class ElfDebateContent(BaseModel):
    """The model-written portions of one elf's debate contribution."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    statement: NonEmptyString
    challenge_reason: NonEmptyString


class DebateEntry(ElfDebateContent):
    """A complete, backend-attributed elf argument."""

    elf_type: ElfType
    defending_gift: NonEmptyString
    challenged_elf: ElfType


class AlternativeGiftReason(BaseModel):
    """Why one of Santa's two non-winning recommendations was not selected."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    elf_type: ElfType
    gift_name: NonEmptyString
    reason: NonEmptyString


class SantaVerdictContent(BaseModel):
    """Santa's structured evaluation before the backend assigns the gift ID."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    winning_elf: ElfType
    winning_gift_name: NonEmptyString
    verdict_title: NonEmptyString
    verdict_reasoning: NonEmptyString
    why_this_gift_won: NonEmptyString
    why_other_gifts_were_not_selected: list[AlternativeGiftReason] = Field(
        min_length=2,
        max_length=2,
    )
    santa_message: NonEmptyString


class SantaVerdict(SantaVerdictContent):
    """A validated verdict tied to the persisted winning recommendation."""

    winning_gift_id: int = Field(gt=0)


class RecommendationResponse(BaseModel):
    """Saved recommendations, one-round debate, and Santa's optional verdict."""

    session_id: int
    recipient_name: str
    recipient: RecipientSummary
    recommendations: list[GiftRecommendation] = Field(min_length=3, max_length=3)
    debate: list[DebateEntry] = Field(default_factory=list)
    debate_status: Literal["available", "unavailable"]
    santa_verdict: SantaVerdict | None = None
    santa_verdict_status: Literal["available", "unavailable"]
