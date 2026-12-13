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


class RecommendationResponse(BaseModel):
    """The saved session ID and its three elf recommendations."""

    session_id: int
    recipient_name: str
    recommendations: list[GiftRecommendation] = Field(min_length=3, max_length=3)
