"""API endpoint that creates a session and saves three elf recommendations."""

import json
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.models.gift_debate_entry import GiftDebateEntry
from app.models.gift_session import GiftSession
from app.models.gift_suggestion import GiftSuggestion
from app.models.santa_verdict import SantaVerdict as SantaVerdictRecord
from app.schemas.recommendation import (
    DebateEntry,
    ElfType,
    RecipientSummary,
    RecommendationRequest,
    RecommendationResponse,
    SantaVerdict,
)
from app.services.debate_service import (
    DebateGenerationError,
    DebateService,
    debate_service,
)
from app.services.elf_service import (
    ElfService,
    RecommendationGenerationError,
    elf_service,
)
from app.services.groq_service import (
    GroqAuthenticationError,
    GroqModelUnavailableError,
    GroqNotConfiguredError,
    GroqRateLimitError,
    GroqRequestRejectedError,
    GroqServiceError,
    GroqTimeoutError,
)
from app.services.gift_image_service import GiftImageService, gift_image_service
from app.services.santa_service import (
    SantaService,
    SantaVerdictError,
    santa_service,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/gifts", tags=["gift recommendations"])


def get_elf_service() -> ElfService:
    """Provide the shared elf service; replaceable in tests."""
    return elf_service


def get_gift_image_service() -> GiftImageService:
    """Provide the shared image service; replaceable in tests."""
    return gift_image_service


def get_debate_service() -> DebateService:
    """Provide the shared debate service; replaceable in tests."""
    return debate_service


def get_santa_service() -> SantaService:
    """Provide the shared Santa judge; replaceable in tests."""
    return santa_service


@router.post(
    "/recommend/",
    response_model=RecommendationResponse,
    status_code=201,
    responses={
        502: {"description": "Groq request or recommendation generation failed."},
        503: {"description": "Groq is not configured or is rate-limiting requests."},
    },
)
async def recommend_gifts(
    request: RecommendationRequest,
    database: Session = Depends(get_db),
    elves: ElfService = Depends(get_elf_service),
    images: GiftImageService = Depends(get_gift_image_service),
    debates: DebateService = Depends(get_debate_service),
    santa: SantaService = Depends(get_santa_service),
) -> RecommendationResponse:
    """Generate, validate, and save one recommendation from each elf."""
    try:
        recommendations = await elves.generate_recommendations(request)
    except GroqNotConfiguredError:
        raise HTTPException(
            status_code=503,
            detail="Groq is not configured. Set GROQ_API_KEY in the backend environment.",
        ) from None
    except GroqRateLimitError:
        raise HTTPException(
            status_code=503,
            detail="Groq is temporarily rate-limiting requests. Please try again later.",
        ) from None
    except GroqAuthenticationError:
        raise HTTPException(
            status_code=502,
            detail="Groq rejected the backend API key. Verify GROQ_API_KEY.",
        ) from None
    except GroqModelUnavailableError:
        raise HTTPException(
            status_code=502,
            detail=(
                "The configured Groq model is unavailable to this account. "
                "Verify GROQ_MODEL and account access."
            ),
        ) from None
    except GroqRequestRejectedError:
        raise HTTPException(
            status_code=502,
            detail="Groq rejected the request. Verify the configured model and request options.",
        ) from None
    except GroqTimeoutError:
        raise HTTPException(
            status_code=504,
            detail="Groq did not respond in time. Please try again.",
        ) from None
    except (GroqServiceError, RecommendationGenerationError):
        raise HTTPException(
            status_code=502,
            detail="Gift recommendations could not be generated. Please try again.",
        ) from None

    image_urls = await images.generate_images(recommendations, database)
    recommendations = [
        recommendation.model_copy(update={"image_url": image_url})
        for recommendation, image_url in zip(recommendations, image_urls, strict=True)
    ]

    session = GiftSession(
        browser_session_id=str(request.browser_session_id),
        recipient_name=request.recipient_name,
        relationship=request.relationship,
        recipient_interests=json.dumps(
            request.recipient_interests,
            ensure_ascii=False,
        ),
        budget=request.budget,
        currency=request.currency,
        occasion=request.occasion,
        additional_preferences=request.additional_preferences,
    )
    saved_suggestions: list[GiftSuggestion] = []
    try:
        database.add(session)
        database.flush()
        saved_suggestions = [
            GiftSuggestion(
                session_id=session.id,
                elf_type=recommendation.elf_type,
                gift_name=recommendation.gift_name,
                description=recommendation.description,
                estimated_price=recommendation.estimated_price,
                reasoning=recommendation.reasoning,
                image_url=recommendation.image_url,
                matched_interests=json.dumps(
                    recommendation.matched_interests,
                    ensure_ascii=False,
                ),
                why_it_is_special=recommendation.why_it_is_special,
            )
            for recommendation in recommendations
        ]
        database.add_all(saved_suggestions)
        database.flush()
        database.commit()
    except SQLAlchemyError:
        database.rollback()
        raise

    gift_ids_by_elf: dict[ElfType, int] = {
        recommendation.elf_type: suggestion.id
        for recommendation, suggestion in zip(
            recommendations,
            saved_suggestions,
            strict=True,
        )
    }

    debate_entries: list[DebateEntry] = []
    debate_status: Literal["available", "unavailable"] = "unavailable"
    try:
        debate_entries = await debates.generate_debate(request, recommendations)
        debate_status = "available"
    except (DebateGenerationError, GroqServiceError) as error:
        logger.warning(
            "Elf debate is unavailable (%s)",
            type(error).__name__,
        )

    verdict: SantaVerdict | None = None
    verdict_status: Literal["available", "unavailable"] = "unavailable"
    if debate_status == "available":
        try:
            verdict = await santa.select_winner(
                request,
                recommendations,
                debate_entries,
                gift_ids_by_elf,
            )
            verdict_status = "available"
        except (SantaVerdictError, GroqServiceError) as error:
            logger.warning(
                "Santa's verdict is unavailable (%s)",
                type(error).__name__,
            )

    try:
        if debate_entries:
            database.add_all(
                [
                    GiftDebateEntry(
                        session_id=session.id,
                        elf_type=entry.elf_type,
                        defending_gift_id=gift_ids_by_elf[entry.elf_type],
                        statement=entry.statement,
                        challenged_elf=entry.challenged_elf,
                        challenge_reason=entry.challenge_reason,
                    )
                    for entry in debate_entries
                ]
            )
        if verdict is not None:
            database.add(
                SantaVerdictRecord(
                    session_id=session.id,
                    winning_gift_id=verdict.winning_gift_id,
                    winning_elf=verdict.winning_elf,
                    winning_gift_name=verdict.winning_gift_name,
                    verdict_title=verdict.verdict_title,
                    verdict_reasoning=verdict.verdict_reasoning,
                    why_this_gift_won=verdict.why_this_gift_won,
                    why_other_gifts_were_not_selected=[
                        reason.model_dump()
                        for reason in verdict.why_other_gifts_were_not_selected
                    ],
                    santa_message=verdict.santa_message,
                )
            )
        if debate_entries or verdict is not None:
            database.commit()
    except SQLAlchemyError as error:
        database.rollback()
        logger.warning(
            "Optional debate or verdict history could not be saved (%s)",
            type(error).__name__,
        )

    return RecommendationResponse(
        session_id=session.id,
        recipient_name=session.recipient_name,
        recipient=RecipientSummary.model_validate(
            request.model_dump(
                exclude={"browser_session_id"},
            )
        ),
        recommendations=recommendations,
        debate=debate_entries,
        debate_status=debate_status,
        santa_verdict=verdict,
        santa_verdict_status=verdict_status,
    )
