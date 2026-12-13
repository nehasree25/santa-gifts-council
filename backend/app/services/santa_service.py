"""Use Santa as an impartial judge of the recommendations and elf debate."""

import json
import logging
import re
from collections.abc import Mapping, Sequence

from pydantic import ValidationError

from app.schemas.recommendation import (
    ElfType,
    GiftRecommendation,
    RecommendationRequest,
    SantaVerdict,
    SantaVerdictContent,
    DebateEntry,
)
from app.services.elf_service import ELF_TYPES
from app.services.groq_service import (
    GroqRequestError,
    GroqService,
    GroqTimeoutError,
    groq_service,
)
from app.services.prompt_templates import SANTA_SYSTEM_PROMPT, SANTA_TEMPERATURE

logger = logging.getLogger(__name__)
MAX_VERDICT_ATTEMPTS = 3


class SantaVerdictError(Exception):
    """Raised when Santa cannot return a valid winner from the saved gifts."""


class SantaService:
    """Requests and validates Santa's single final decision."""

    def __init__(self, groq: GroqService | None = None) -> None:
        self.groq = groq or groq_service

    async def select_winner(
        self,
        recipient: RecommendationRequest,
        recommendations: Sequence[GiftRecommendation],
        debate: Sequence[DebateEntry],
        gift_ids_by_elf: Mapping[ElfType, int],
    ) -> SantaVerdict:
        """Select exactly one persisted recommendation after reviewing the debate."""
        recommendations_by_elf = {
            recommendation.elf_type: recommendation
            for recommendation in recommendations
        }
        debate_by_elf = {entry.elf_type: entry for entry in debate}
        if (
            set(recommendations_by_elf) != set(ELF_TYPES)
            or set(debate_by_elf) != set(ELF_TYPES)
            or any(elf_type not in gift_ids_by_elf for elf_type in ELF_TYPES)
        ):
            raise SantaVerdictError(
                "Santa requires three recommendations, debate entries, and saved IDs."
            )

        payload = {
            "recipient": recipient.model_dump(
                exclude={"browser_session_id"},
                exclude_none=True,
            ),
            "recommendations": [
                recommendation.model_dump() for recommendation in recommendations
            ],
            "elf_arguments": [
                entry.model_dump()
                for entry in debate
            ],
            "evaluation_criteria": [
                "relevance to recipient interests",
                "practical usefulness",
                "personal and emotional value",
                "creativity and uniqueness",
                "budget suitability",
                "overall suitability",
            ],
            "selection_rule": (
                "Choose one existing recommendation. Copy its elf_type and "
                "gift_name exactly. Do not invent, combine, or rename a gift."
            ),
        }
        user_prompt = json.dumps(payload, ensure_ascii=False)
        validation_feedback = "The response did not pass validation."

        for attempt in range(MAX_VERDICT_ATTEMPTS):
            try:
                raw_response = await self.groq.complete_chat(
                    system_prompt=SANTA_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    temperature=SANTA_TEMPERATURE,
                )
            except (GroqRequestError, GroqTimeoutError) as error:
                if attempt + 1 == MAX_VERDICT_ATTEMPTS:
                    raise
                logger.warning(
                    "Santa verdict request failed; retrying (%s)",
                    type(error).__name__,
                )
                continue

            try:
                content = SantaVerdictContent.model_validate_json(raw_response)
                self._validate_verdict(content, recommendations_by_elf)
                return SantaVerdict(
                    **content.model_dump(),
                    winning_gift_id=gift_ids_by_elf[content.winning_elf],
                )
            except ValidationError as error:
                validation_feedback = (
                    "The JSON did not match the required verdict schema: "
                    f"{error.errors()[0]['type']}."
                )
            except ValueError as error:
                validation_feedback = str(error)

            if attempt + 1 < MAX_VERDICT_ATTEMPTS:
                user_prompt += (
                    "\nCorrect the verdict. "
                    f"{validation_feedback} Select one exact supplied gift and "
                    "include reasons for the other two only."
                )
                continue

            logger.warning("Santa verdict failed validation")
            raise SantaVerdictError from None

        raise SantaVerdictError

    @classmethod
    def _validate_verdict(
        cls,
        verdict: SantaVerdictContent,
        recommendations_by_elf: Mapping[ElfType, GiftRecommendation],
    ) -> None:
        winning_recommendation = recommendations_by_elf[verdict.winning_elf]
        if cls._normalize_name(verdict.winning_gift_name) != cls._normalize_name(
            winning_recommendation.gift_name
        ):
            raise ValueError("winning_gift_must_match_existing_recommendation")

        expected_alternatives = {
            (elf_type, cls._normalize_name(recommendation.gift_name))
            for elf_type, recommendation in recommendations_by_elf.items()
            if elf_type != verdict.winning_elf
        }
        actual_alternatives = {
            (alternative.elf_type, cls._normalize_name(alternative.gift_name))
            for alternative in verdict.why_other_gifts_were_not_selected
        }
        if actual_alternatives != expected_alternatives:
            raise ValueError("alternative_reasons_must_match_other_two_gifts")

    @staticmethod
    def _normalize_name(gift_name: str) -> str:
        return re.sub(r"\W+", "", gift_name.casefold())


santa_service = SantaService()
