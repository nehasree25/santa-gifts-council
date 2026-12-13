"""Generate one structured, bounded debate statement per gift elf."""

import json
import logging
from collections.abc import Sequence

from pydantic import ValidationError

from app.schemas.recommendation import (
    DebateEntry,
    ElfDebateContent,
    ElfType,
    GiftRecommendation,
    RecommendationRequest,
)
from app.services.elf_service import ELF_TYPES
from app.services.groq_service import GroqService, groq_service
from app.services.prompt_templates import (
    ELF_DEBATE_SYSTEM_PROMPTS,
    ELF_TEMPERATURES,
)

logger = logging.getLogger(__name__)
CHALLENGE_TARGETS: dict[ElfType, ElfType] = {
    "practical": "chaotic",
    "sentimental": "practical",
    "chaotic": "sentimental",
}
MAX_VALIDATION_ATTEMPTS = 2


class DebateGenerationError(Exception):
    """Raised when an elf cannot produce a valid debate contribution."""


class DebateService:
    """Runs exactly one independent, structured debate contribution per elf."""

    def __init__(self, groq: GroqService | None = None) -> None:
        self.groq = groq or groq_service

    async def generate_debate(
        self,
        recipient: RecommendationRequest,
        recommendations: Sequence[GiftRecommendation],
    ) -> list[DebateEntry]:
        """Create three entries, each defending one gift and challenging another."""
        recommendations_by_elf = {
            recommendation.elf_type: recommendation
            for recommendation in recommendations
        }
        if set(recommendations_by_elf) != set(ELF_TYPES):
            raise DebateGenerationError(
                "Debate requires one recommendation from each elf."
            )

        entries: list[DebateEntry] = []
        recipient_data = recipient.model_dump(
            exclude={"browser_session_id"},
            exclude_none=True,
        )
        recommendation_data = [
            recommendation.model_dump(exclude={"image_url"})
            for recommendation in recommendations
        ]

        for elf_type in ELF_TYPES:
            own_recommendation = recommendations_by_elf[elf_type]
            challenged_elf = CHALLENGE_TARGETS[elf_type]
            challenged_recommendation = recommendations_by_elf[challenged_elf]
            user_prompt = json.dumps(
                {
                    "recipient": recipient_data,
                    "recommendations": recommendation_data,
                    "your_elf_type": elf_type,
                    "your_gift_name": own_recommendation.gift_name,
                    "gift_to_challenge": {
                        "elf_type": challenged_elf,
                        "gift_name": challenged_recommendation.gift_name,
                    },
                    "output_rules": {
                        "defend": (
                            "Explain why your assigned gift suits this recipient, "
                            "including interests and budget."
                        ),
                        "challenge": (
                            "Respectfully explain a weakness in the assigned "
                            "competing gift."
                        ),
                        "limited_debate": (
                            "This is the elf's only statement in a single debate "
                            "round; do not ask follow-up questions."
                        ),
                    },
                },
                ensure_ascii=False,
            )

            for attempt in range(MAX_VALIDATION_ATTEMPTS):
                raw_response = await self.groq.complete_chat(
                    system_prompt=ELF_DEBATE_SYSTEM_PROMPTS[elf_type],
                    user_prompt=user_prompt,
                    temperature=ELF_TEMPERATURES[elf_type],
                )
                try:
                    content = ElfDebateContent.model_validate_json(raw_response)
                    entries.append(
                        DebateEntry(
                            elf_type=elf_type,
                            statement=content.statement,
                            defending_gift=own_recommendation.gift_name,
                            challenged_elf=challenged_elf,
                            challenge_reason=content.challenge_reason,
                        )
                    )
                    break
                except ValidationError as error:
                    if attempt + 1 < MAX_VALIDATION_ATTEMPTS:
                        user_prompt += (
                            "\nReturn corrected JSON with the required concise "
                            "statement and challenge_reason fields only."
                        )
                        continue
                    logger.warning(
                        "Elf debate response failed validation (%s, %s)",
                        elf_type,
                        error.errors()[0]["type"],
                    )
                    raise DebateGenerationError from None

        return entries


debate_service = DebateService()
