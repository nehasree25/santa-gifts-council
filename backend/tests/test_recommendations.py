"""Focused tests for elf output validation and recommendation persistence."""

import asyncio
import json
import unittest
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import unquote
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient
from groq import (
    APIConnectionError,
    BadRequestError,
    NotFoundError,
    RateLimitError,
)
from httpx import ConnectError, Request, Response, TimeoutException
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.connection import Base, get_db
from app.database.migrations import (
    add_gift_suggestion_history_fields,
    add_gift_suggestion_image_url,
)
from app.main import app
from app.models.gift_debate_entry import GiftDebateEntry
from app.models.gift_image_cache import GiftImageCache
from app.models.gift_selection import GiftSelection
from app.models.gift_session import GiftSession
from app.models.gift_suggestion import GiftSuggestion
from app.models.santa_verdict import SantaVerdict as SantaVerdictRecord
from app.routers.recommendation import (
    get_debate_service,
    get_elf_service,
    get_gift_image_service,
    get_santa_service,
)
from app.schemas.recommendation import (
    DebateEntry,
    GiftRecommendation,
    RecommendationRequest,
    SantaVerdict,
)
from app.services.debate_service import DebateGenerationError, DebateService
from app.services.elf_service import (
    ELF_TYPES,
    ElfService,
    RecommendationGenerationError,
)
from app.services.santa_service import SantaService, SantaVerdictError
from app.services.gift_image_service import (
    GiftImageService,
    _parse_retry_after,
    build_gift_image_cache_key,
    build_gift_image_prompt,
    generate_gift_image,
    get_cached_gift_image,
)
from app.services.groq_service import (
    GroqModelUnavailableError,
    GroqNotConfiguredError,
    GroqRateLimitError,
    GroqRequestError,
    GroqRequestRejectedError,
    GroqService,
    GroqTokenLimitError,
)
from app.services.prompt_templates import ELF_SYSTEM_PROMPTS

BROWSER_SESSION_A = "11111111-1111-4111-8111-111111111111"
BROWSER_SESSION_B = "22222222-2222-4222-8222-222222222222"


def make_recommendation(elf_type: str, gift_name: str) -> dict[str, Any]:
    """Create a valid test recommendation matching the public response schema."""
    return {
        "elf_type": elf_type,
        "gift_name": gift_name,
        "description": f"A thoughtful {gift_name.lower()} gift.",
        "estimated_price": 1200,
        "reasoning": "It connects with the recipient's interests.",
        "matched_interests": ["Gardening"],
        "why_it_is_special": "It is tailored to the recipient.",
    }


class FakeGroq:
    """Return queued outputs without making an external API request."""

    def __init__(self, outputs: dict[str, list[Any]]) -> None:
        self.outputs = {
            elf_type: deque(responses)
            for elf_type, responses in outputs.items()
        }
        self.calls: list[tuple[str, str, float]] = []

    async def complete_chat(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
    ) -> str:
        elf_type = next(
            name
            for name, prompt in ELF_SYSTEM_PROMPTS.items()
            if prompt == system_prompt
        )
        self.calls.append((elf_type, user_prompt, temperature))
        value = self.outputs[elf_type].popleft()
        if isinstance(value, str):
            return value
        model_fields = {
            key: field_value
            for key, field_value in value.items()
            if key != "elf_type"
        }
        return json.dumps(model_fields)


class QueuedCompletionGroq:
    """Return queued JSON bodies for debate and Santa service tests."""

    def __init__(self, outputs: list[str | dict[str, Any]]) -> None:
        self.outputs = deque(outputs)
        self.calls: list[tuple[str, str, float]] = []

    async def complete_chat(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float,
    ) -> str:
        self.calls.append((system_prompt, user_prompt, temperature))
        value = self.outputs.popleft()
        return value if isinstance(value, str) else json.dumps(value)


def make_request() -> RecommendationRequest:
    return RecommendationRequest(
        recipient_name="Father",
        relationship="Father",
        recipient_interests=["Gardening", "Reading", "Technology"],
        budget=2000,
        currency="INR",
        occasion="Christmas",
        additional_preferences="Useful and personalized gifts.",
        browser_session_id=BROWSER_SESSION_A,
    )


def make_api_recommendation_payload(
    browser_session_id: str = BROWSER_SESSION_A,
    recipient_name: str = "Father",
) -> dict[str, Any]:
    return {
        "browser_session_id": browser_session_id,
        "recipient_name": recipient_name,
        "relationship": "Father",
        "recipient_interests": ["Gardening"],
        "budget": 2000,
        "currency": "INR",
        "occasion": "Christmas",
        "additional_preferences": "Useful and personalized gifts.",
    }


def make_image_response(
    status_code: int = 200,
    *,
    content_type: str = "image/jpeg",
    content: bytes = b"\xff\xd8test-image",
    headers: dict[str, str] | None = None,
    url: str = "https://image.pollinations.ai/prompt/test?width=768&height=768",
) -> Response:
    response_headers = {"Content-Type": content_type}
    if headers:
        response_headers.update(headers)
    return Response(
        status_code=status_code,
        headers=response_headers,
        content=content,
        request=Request("GET", url),
    )


def make_fake_image_client(side_effect: Any) -> AsyncMock:
    """Create an async HTTP client test double."""
    fake_client = AsyncMock()
    if isinstance(side_effect, (list, tuple, BaseException)):
        fake_client.get.side_effect = side_effect
    else:
        fake_client.get.return_value = side_effect
    fake_client.__aenter__.return_value = fake_client
    return fake_client


def make_debate_entries(
    recommendations: list[GiftRecommendation],
) -> list[DebateEntry]:
    challenged_elf = {
        "practical": "chaotic",
        "sentimental": "practical",
        "chaotic": "sentimental",
    }
    by_elf = {recommendation.elf_type: recommendation for recommendation in recommendations}
    return [
        DebateEntry(
            elf_type=elf_type,
            statement=f"{elf_type.title()} Elf defends the gift using recipient context.",
            defending_gift=by_elf[elf_type].gift_name,
            challenged_elf=challenged_elf[elf_type],
            challenge_reason=f"{challenged_elf[elf_type].title()} Elf's gift has a tradeoff.",
        )
        for elf_type in ELF_TYPES
    ]


def make_santa_verdict_content(
    recommendations: list[GiftRecommendation],
    winning_elf: str = "sentimental",
) -> dict[str, Any]:
    by_elf = {recommendation.elf_type: recommendation for recommendation in recommendations}
    winner = by_elf[winning_elf]
    return {
        "winning_elf": winning_elf,
        "winning_gift_name": winner.gift_name,
        "verdict_title": "The Heartfelt Holiday Choice",
        "verdict_reasoning": "It balances the recipient's interests and relationship.",
        "why_this_gift_won": "It is personal and within the stated budget.",
        "why_other_gifts_were_not_selected": [
            {
                "elf_type": recommendation.elf_type,
                "gift_name": recommendation.gift_name,
                "reason": "Another option fit the recipient more completely.",
            }
            for recommendation in recommendations
            if recommendation.elf_type != winning_elf
        ],
        "santa_message": "Ho ho ho! This thoughtful choice brings the right magic.",
    }


class ElfServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_elf_can_generate_independently(self) -> None:
        for elf_type in ELF_TYPES:
            with self.subTest(elf_type=elf_type):
                fake_groq = FakeGroq(
                    {
                        elf_type: [
                            make_recommendation(elf_type, f"{elf_type.title()} Gift")
                        ]
                    }
                )

                result = await ElfService(fake_groq).generate_one(
                    recipient=make_request(),
                    elf_type=elf_type,
                )

                self.assertEqual(result.elf_type, elf_type)
                self.assertEqual(
                    set(result.model_dump()) - {"elf_type", "image_url"},
                    {
                        "gift_name",
                        "description",
                        "estimated_price",
                        "reasoning",
                        "matched_interests",
                        "why_it_is_special",
                    },
                )

    async def test_each_elf_returns_a_distinct_valid_recommendation(self) -> None:
        names = {
            "practical": "Gardening Tool Set",
            "sentimental": "Family Memory Journal",
            "chaotic": "Indoor Herb Growing Adventure",
        }
        fake_groq = FakeGroq(
            {
                elf_type: [make_recommendation(elf_type, name)]
                for elf_type, name in names.items()
            }
        )

        results = await ElfService(fake_groq).generate_recommendations(
            make_request()
        )

        self.assertEqual([item.elf_type for item in results], list(ELF_TYPES))
        self.assertEqual({item.gift_name for item in results}, set(names.values()))
        self.assertEqual(len(fake_groq.calls), 3)
        self.assertEqual(
            {call[0] for call in fake_groq.calls},
            set(ELF_TYPES),
        )

    async def test_malformed_output_is_retried_once(self) -> None:
        fake_groq = FakeGroq(
            {
                "practical": [
                    "not JSON",
                    make_recommendation("practical", "Practical Gift"),
                ]
            }
        )

        result = await ElfService(fake_groq).generate_one(
            recipient=make_request(),
            elf_type="practical",
        )

        self.assertEqual(result.gift_name, "Practical Gift")
        self.assertEqual(len(fake_groq.calls), 2)

    async def test_incomplete_json_object_is_retried_once(self) -> None:
        fake_groq = FakeGroq(
            {
                "sentimental": [
                    '{"gift_name":"Incomplete"}',
                    make_recommendation("sentimental", "Complete Gift"),
                ]
            }
        )

        result = await ElfService(fake_groq).generate_one(
            recipient=make_request(),
            elf_type="sentimental",
        )

        self.assertEqual(result.elf_type, "sentimental")
        self.assertEqual(result.gift_name, "Complete Gift")
        self.assertEqual(len(fake_groq.calls), 2)

    async def test_repeated_over_budget_output_fails_instead_of_being_accepted(
        self,
    ) -> None:
        over_budget = make_recommendation("practical", "Too Expensive")
        over_budget["estimated_price"] = 2001
        fake_groq = FakeGroq({"practical": [over_budget, over_budget]})

        with self.assertRaises(RecommendationGenerationError):
            await ElfService(fake_groq).generate_one(
                recipient=make_request(),
                elf_type="practical",
            )
        self.assertEqual(len(fake_groq.calls), 2)

    async def test_rejects_interests_not_in_the_request(self) -> None:
        recommendation = make_recommendation("practical", "Practical Gift")
        recommendation["matched_interests"] = ["Skiing"]
        fake_groq = FakeGroq(
            {"practical": [recommendation, recommendation]}
        )

        with self.assertRaises(RecommendationGenerationError):
            await ElfService(fake_groq).generate_one(
                recipient=make_request(),
                elf_type="practical",
            )

    async def test_duplicate_gift_name_is_requested_again(self) -> None:
        fake_groq = FakeGroq(
            {
                "practical": [
                    make_recommendation("practical", "Garden Kit"),
                ],
                "sentimental": [
                    make_recommendation("sentimental", "Garden Kit"),
                    make_recommendation("sentimental", "Family Story Book"),
                ],
                "chaotic": [
                    make_recommendation("chaotic", "Indoor Herb Adventure"),
                ],
            }
        )

        results = await ElfService(fake_groq).generate_recommendations(
            make_request()
        )

        self.assertEqual(len({item.gift_name for item in results}), 3)
        sentimental_prompts = [
            prompt
            for elf_type, prompt, _ in fake_groq.calls
            if elf_type == "sentimental"
        ]
        self.assertEqual(len(sentimental_prompts), 2)
        retry_prompt = sentimental_prompts[1]
        self.assertIn("Garden Kit", retry_prompt)


class GroqServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_completion_requests_1200_output_tokens(self) -> None:
        completion = Mock(
            choices=[Mock(message=Mock(content='{"gift_name":"Gift"}'))]
        )
        client = Mock()
        client.chat.completions.create = AsyncMock(return_value=completion)

        with (
            patch("app.services.groq_service.settings.groq_api_key", "test-secret"),
            patch("app.services.groq_service.AsyncGroq", return_value=client),
        ):
            result = await GroqService().complete_chat(
                system_prompt="system",
                user_prompt="user",
                temperature=0.5,
            )

        self.assertEqual(result, '{"gift_name":"Gift"}')
        self.assertEqual(
            client.chat.completions.create.call_args.kwargs[
                "max_completion_tokens"
            ],
            1200,
        )

    async def test_missing_api_key_fails_before_client_creation(self) -> None:
        with (
            patch("app.services.groq_service.settings.groq_api_key", ""),
            patch("app.services.groq_service.AsyncGroq") as sdk_client,
        ):
            with self.assertRaises(GroqNotConfiguredError):
                await GroqService().complete_chat(
                    system_prompt="system",
                    user_prompt="user",
                    temperature=0.5,
                )

        sdk_client.assert_not_called()

    async def test_api_status_error_logs_safe_json_and_preserves_cause(self) -> None:
        response = Response(
            status_code=400,
            json={
                "error": {
                    "message": "Unsupported parameter: reasoning",
                    "debug": "test-secret",
                }
            },
            request=Request(
                "POST",
                "https://api.groq.com/openai/v1/chat/completions",
            ),
        )
        bad_request = BadRequestError(
            "Groq rejected test-secret",
            response=response,
            body=response.json(),
        )
        client = Mock()
        client.chat.completions.create = AsyncMock(side_effect=bad_request)

        with (
            patch("app.services.groq_service.settings.groq_api_key", "test-secret"),
            patch("app.services.groq_service.AsyncGroq", return_value=client),
            self.assertLogs("app.services.groq_service", level="ERROR") as captured,
        ):
            with self.assertRaises(GroqRequestRejectedError) as caught:
                await GroqService().complete_chat(
                    system_prompt="system",
                    user_prompt="user",
                    temperature=0.5,
                )

        log_output = "\n".join(captured.output)
        self.assertIn("status=400", log_output)
        self.assertIn("error_type=BadRequestError", log_output)
        self.assertIn("Unsupported parameter: reasoning", log_output)
        self.assertIn('"debug": "[REDACTED]"', log_output)
        self.assertNotIn("test-secret", log_output)
        self.assertIs(caught.exception.__cause__, bad_request)

    async def test_json_token_limit_error_is_classified(self) -> None:
        response = Response(
            status_code=400,
            json={
                "error": {
                    "message": "Failed to generate JSON. Please adjust your prompt.",
                    "type": "invalid_request_error",
                    "code": "json_validate_failed",
                    "failed_generation": (
                        "max completion tokens reached before generating a valid document"
                    ),
                }
            },
            request=Request(
                "POST",
                "https://api.groq.com/openai/v1/chat/completions",
            ),
        )
        token_error = BadRequestError(
            "Groq could not complete JSON",
            response=response,
            body=response.json(),
        )
        client = Mock()
        client.chat.completions.create = AsyncMock(side_effect=token_error)

        with (
            patch("app.services.groq_service.settings.groq_api_key", "test-secret"),
            patch("app.services.groq_service.AsyncGroq", return_value=client),
            self.assertLogs("app.services.groq_service", level="ERROR") as captured,
        ):
            with self.assertRaises(GroqTokenLimitError) as caught:
                await GroqService().complete_chat(
                    system_prompt="system",
                    user_prompt="user",
                    temperature=0.5,
                )

        log_output = "\n".join(captured.output)
        self.assertIn("json_validate_failed", log_output)
        self.assertIn("max completion tokens reached", log_output)
        self.assertNotIn("test-secret", log_output)
        self.assertIs(caught.exception.__cause__, token_error)

    async def test_unavailable_model_is_identified_without_provider_body(self) -> None:
        response = Response(
            status_code=404,
            request=Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
        )
        not_found = NotFoundError(
            "model unavailable",
            response=response,
            body={"error": {"message": "provider details"}},
        )
        client = Mock()
        client.chat.completions.create = AsyncMock(side_effect=not_found)

        with (
            patch("app.services.groq_service.settings.groq_api_key", "test-secret"),
            patch("app.services.groq_service.AsyncGroq", return_value=client),
        ):
            with self.assertRaises(GroqModelUnavailableError) as caught:
                await GroqService().complete_chat(
                    system_prompt="system",
                    user_prompt="user",
                    temperature=0.5,
                )

        self.assertNotIn("provider details", str(caught.exception))
        self.assertNotIn("test-secret", str(caught.exception))

    async def test_rate_limit_is_reported_without_provider_details(self) -> None:
        response = Response(
            status_code=429,
            request=Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
        )
        rate_limit = RateLimitError(
            "rate limit",
            response=response,
            body={"error": {"message": "rate limit"}},
        )
        client = Mock()
        client.chat.completions.create = AsyncMock(side_effect=rate_limit)

        with (
            patch("app.services.groq_service.settings.groq_api_key", "test-secret"),
            patch("app.services.groq_service.AsyncGroq", return_value=client),
        ):
            with self.assertRaises(GroqRateLimitError) as caught:
                await GroqService().complete_chat(
                    system_prompt="system",
                    user_prompt="user",
                    temperature=0.5,
                )

        self.assertNotIn("test-secret", str(caught.exception))

    async def test_provider_error_is_sanitized(self) -> None:
        connection_error = APIConnectionError(
            message="provider details and test-secret",
            request=Request(
                "POST",
                "https://api.groq.com/openai/v1/chat/completions",
            ),
        )
        client = Mock()
        client.chat.completions.create = AsyncMock(
            side_effect=connection_error
        )

        with (
            patch("app.services.groq_service.settings.groq_api_key", "test-secret"),
            patch("app.services.groq_service.AsyncGroq", return_value=client),
        ):
            with self.assertRaises(GroqRequestError) as caught:
                await GroqService().complete_chat(
                    system_prompt="system",
                    user_prompt="user",
                    temperature=0.5,
                )

        self.assertNotIn("test-secret", str(caught.exception))


class GiftImageServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=self.engine)
        self.session_factory = sessionmaker(
            bind=self.engine,
            class_=Session,
            expire_on_commit=False,
        )
        self.addCleanup(self.engine.dispose)
        self.session_local_patch = patch(
            "app.services.gift_image_service.SessionLocal",
            self.session_factory,
        )
        self.session_local_patch.start()
        self.addCleanup(self.session_local_patch.stop)

    def test_cache_key_is_normalized_and_description_specific(self) -> None:
        self.assertEqual(
            build_gift_image_cache_key(" Garden Journal ", "Leather cover"),
            build_gift_image_cache_key("garden journal", "Leather cover "),
        )
        self.assertNotEqual(
            build_gift_image_cache_key("Garden Journal", "Leather cover"),
            build_gift_image_cache_key("Garden Journal", "Wooden cover"),
        )

    async def test_successful_image_is_cached_and_reused_without_pollinations(self) -> None:
        fake_client = make_fake_image_client(make_image_response())
        recommendation = GiftRecommendation.model_validate(
            make_recommendation("practical", "Leather Garden Journal")
        )
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
        ):
            service = GiftImageService()
            first_result = await service.generate_images([recommendation])
            second_result = await service.generate_images([recommendation])

        self.assertEqual(first_result, [second_result[0]])
        self.assertEqual(fake_client.get.await_count, 1)
        with self.session_factory() as database:
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftImageCache)),
                1,
            )
            self.assertEqual(
                get_cached_gift_image(
                    recommendation.gift_name,
                    recommendation.description,
                    database,
                ),
                first_result[0],
            )

    async def test_same_name_with_different_description_gets_separate_images(
        self,
    ) -> None:
        fake_client = make_fake_image_client(
            [
                make_image_response(
                    url="https://image.pollinations.ai/prompt/leather-journal"
                ),
                make_image_response(
                    url="https://image.pollinations.ai/prompt/wooden-journal"
                ),
            ]
        )
        leather_gift = GiftRecommendation.model_validate(
            make_recommendation("practical", "Garden Journal")
        )
        wooden_data = make_recommendation("sentimental", "Garden Journal")
        wooden_data["description"] = "A handmade wooden journal for gardening."
        wooden_gift = GiftRecommendation.model_validate(wooden_data)
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ),
        ):
            image_urls = await GiftImageService().generate_images(
                [leather_gift, wooden_gift]
            )

        self.assertEqual(fake_client.get.await_count, 2)
        self.assertEqual(
            image_urls,
            [
                "https://image.pollinations.ai/prompt/leather-journal",
                "https://image.pollinations.ai/prompt/wooden-journal",
            ],
        )
        self.assertNotEqual(
            build_gift_image_cache_key(
                leather_gift.gift_name,
                leather_gift.description,
            ),
            build_gift_image_cache_key(
                wooden_gift.gift_name,
                wooden_gift.description,
            ),
        )

    async def test_failed_image_is_not_written_to_success_cache(self) -> None:
        fake_client = make_fake_image_client(
            [
                make_image_response(
                    503,
                    content_type="text/plain",
                    content=b"temporarily unavailable",
                )
                for _ in range(3)
            ]
        )
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ),
        ):
            image_url = await generate_gift_image(
                "Uncached gift",
                "A special gift that may be retried later.",
            )

        self.assertIsNone(image_url)
        with self.session_factory() as database:
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftImageCache)),
                0,
            )

    async def test_concurrent_requests_for_same_gift_share_one_generation(self) -> None:
        fake_client = make_fake_image_client(make_image_response())
        database_one = self.session_factory()
        database_two = self.session_factory()
        try:
            with (
                patch(
                    "app.services.gift_image_service.settings.image_generation_enabled",
                    True,
                ),
                patch(
                    "app.services.gift_image_service.httpx.AsyncClient",
                    return_value=fake_client,
                ),
            ):
                results = await asyncio.gather(
                    generate_gift_image(
                        "Shared gift",
                        "A matching product description.",
                        database=database_one,
                    ),
                    generate_gift_image(
                        "Shared gift",
                        "A matching product description.",
                        database=database_two,
                    ),
                )

            self.assertEqual(results[0], results[1])
            self.assertEqual(fake_client.get.await_count, 1)
            self.assertEqual(
                database_one.scalar(select(func.count()).select_from(GiftImageCache)),
                1,
            )
        finally:
            database_one.close()
            database_two.close()

    async def test_cache_survives_reopening_a_file_backed_database(self) -> None:
        fake_client = make_fake_image_client(make_image_response())
        with TemporaryDirectory() as temporary_directory:
            database_url = URL.create(
                "sqlite",
                database=str(Path(temporary_directory) / "gift-image-cache.sqlite"),
            )
            first_engine = create_engine(
                database_url,
                connect_args={"check_same_thread": False},
            )
            Base.metadata.create_all(bind=first_engine)
            first_factory = sessionmaker(
                bind=first_engine,
                class_=Session,
                expire_on_commit=False,
            )
            try:
                with (
                    patch(
                        "app.services.gift_image_service.settings.image_generation_enabled",
                        True,
                    ),
                    patch(
                        "app.services.gift_image_service.httpx.AsyncClient",
                        return_value=fake_client,
                    ) as client_factory,
                ):
                    with first_factory() as database:
                        first_image = await generate_gift_image(
                            "Persisted gift",
                            "An exact description for reuse.",
                            database=database,
                        )
                    self.assertEqual(
                        first_image,
                        "https://image.pollinations.ai/prompt/test?width=768&height=768",
                    )
                    first_engine.dispose()
                    reopened_engine = create_engine(
                        database_url,
                        connect_args={"check_same_thread": False},
                    )
                    try:
                        reopened_factory = sessionmaker(
                            bind=reopened_engine,
                            class_=Session,
                            expire_on_commit=False,
                        )
                        with reopened_factory() as reopened_database:
                            reused_image = await generate_gift_image(
                                "Persisted gift",
                                "An exact description for reuse.",
                                database=reopened_database,
                            )
                        self.assertEqual(reused_image, first_image)
                    finally:
                        reopened_engine.dispose()
                    client_factory.assert_called_once()
                    self.assertEqual(fake_client.get.await_count, 1)
            finally:
                first_engine.dispose()

    async def test_generates_encoded_prompt_and_validates_image_response(self) -> None:
        fake_client = make_fake_image_client(make_image_response())
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.settings.image_request_timeout",
                17,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ) as client_factory,
        ):
            image_url = await generate_gift_image(
                "Garden/Kit & More",
                "Useful gift for gardening.",
            )

        self.assertEqual(
            image_url,
            "https://image.pollinations.ai/prompt/test?width=768&height=768",
        )
        client_factory.assert_called_once_with(timeout=17, follow_redirects=True)
        request_url = fake_client.get.await_args.args[0]
        self.assertIn("%2F", request_url)
        self.assertIn("%26", request_url)
        self.assertIn("%20", request_url)
        encoded_prompt = request_url.split("/prompt/", 1)[1]
        self.assertEqual(
            unquote(encoded_prompt),
            build_gift_image_prompt(
                "Garden/Kit & More",
                "Useful gift for gardening.",
            ),
        )
        self.assertEqual(fake_client.get.await_args.kwargs["params"], {
            "width": 768,
            "height": 768,
        })

    async def test_generates_sequentially_with_configured_delay(self) -> None:
        fake_client = make_fake_image_client(
            [
                make_image_response(
                    url=f"https://image.pollinations.ai/prompt/{elf_type}"
                )
                for elf_type in ELF_TYPES
            ]
        )
        recommendations = [
            GiftRecommendation.model_validate(
                make_recommendation(elf_type, f"{elf_type.title()} Gift")
            )
            for elf_type in ELF_TYPES
        ]
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.settings.image_generation_delay",
                45,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ) as sleep,
        ):
            image_urls = await GiftImageService().generate_images(recommendations)

        self.assertEqual(len(image_urls), 3)
        self.assertTrue(all(image_urls))
        self.assertEqual(
            image_urls,
            [
                "https://image.pollinations.ai/prompt/practical",
                "https://image.pollinations.ai/prompt/sentimental",
                "https://image.pollinations.ai/prompt/chaotic",
            ],
        )
        self.assertEqual(fake_client.get.await_count, 3)
        request_urls = [
            unquote(call.args[0])
            for call in fake_client.get.await_args_list
        ]
        self.assertIn("Practical Gift", request_urls[0])
        self.assertIn("Sentimental Gift", request_urls[1])
        self.assertIn("Chaotic Gift", request_urls[2])
        self.assertIn("Gardening", request_urls[0])
        self.assertIn("A thoughtful practical gift", request_urls[0])
        self.assertIn("A thoughtful sentimental gift", request_urls[1])
        self.assertIn("A thoughtful chaotic gift", request_urls[2])
        self.assertTrue(all("realistic" in prompt.lower() for prompt in request_urls))
        self.assertIn("useful, orderly professional presentation", request_urls[0])
        self.assertIn("warm, thoughtful, premium presentation", request_urls[1])
        self.assertIn("creative, surprising composition", request_urls[2])
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [45, 45])

    async def test_failed_image_does_not_block_later_recommendations(self) -> None:
        fake_client = make_fake_image_client(
            [
                make_image_response(),
                make_image_response(503, content_type="text/plain", content=b"down"),
                make_image_response(503, content_type="text/plain", content=b"down"),
                make_image_response(503, content_type="text/plain", content=b"down"),
                make_image_response(),
            ]
        )
        recommendations = [
            GiftRecommendation.model_validate(
                make_recommendation(elf_type, f"{elf_type.title()} Gift")
            )
            for elf_type in ELF_TYPES
        ]
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.settings.image_generation_delay",
                0,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ) as sleep,
        ):
            image_urls = await GiftImageService().generate_images(recommendations)

        self.assertEqual(
            image_urls,
            [
                "https://image.pollinations.ai/prompt/test?width=768&height=768",
                None,
                "https://image.pollinations.ai/prompt/test?width=768&height=768",
            ],
        )
        self.assertEqual(fake_client.get.await_count, 5)
        self.assertEqual(
            [call.args[0] for call in sleep.await_args_list],
            [45, 3, 6, 45],
        )

    async def test_503_retries_after_three_seconds_then_succeeds(self) -> None:
        fake_client = make_fake_image_client(
            [
                make_image_response(503, content_type="text/plain", content=b"busy"),
                make_image_response(),
            ]
        )
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.settings.image_rate_limit_max_retry_delay",
                60,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ) as sleep,
        ):
            image_url = await generate_gift_image("Gift", "A suitable gift.")

        self.assertIsNotNone(image_url)
        self.assertEqual(fake_client.get.await_count, 2)
        sleep.assert_awaited_once_with(3)

    async def test_502_and_504_are_retried(self) -> None:
        for status_code in (502, 504):
            with self.subTest(status_code=status_code):
                fake_client = make_fake_image_client(
                    [
                        make_image_response(
                            status_code,
                            content_type="text/plain",
                            content=b"temporarily unavailable",
                        ),
                        make_image_response(),
                    ]
                )
                with (
                    patch(
                        "app.services.gift_image_service.settings.image_generation_enabled",
                        True,
                    ),
                    patch(
                        "app.services.gift_image_service.httpx.AsyncClient",
                        return_value=fake_client,
                    ),
                    patch(
                        "app.services.gift_image_service.asyncio.sleep",
                        new_callable=AsyncMock,
                    ) as sleep,
                ):
                    image_url = await generate_gift_image(
                        f"Gift for HTTP {status_code}",
                        f"A suitable gift after HTTP {status_code}.",
                    )

                self.assertIsNotNone(image_url)
                self.assertEqual(fake_client.get.await_count, 2)
                sleep.assert_awaited_once_with(3)

    async def test_429_respects_retry_after_and_retries_with_backoff(self) -> None:
        fake_client = make_fake_image_client(
            [
                make_image_response(
                    429,
                    content_type="text/plain",
                    content=b"rate limited",
                    headers={"Retry-After": "5"},
                ),
                make_image_response(),
            ]
        )
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.settings.image_generation_delay",
                1,
            ),
            patch(
                "app.services.gift_image_service.settings.image_rate_limit_max_retry_delay",
                60,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ) as sleep,
        ):
            image_url = await generate_gift_image("Gift", "A suitable gift.")

        self.assertEqual(
            image_url,
            "https://image.pollinations.ai/prompt/test?width=768&height=768",
        )
        self.assertEqual(fake_client.get.await_count, 2)
        sleep.assert_awaited_once_with(5)

    async def test_402_retries_only_when_retry_after_is_provided(self) -> None:
        fake_client = make_fake_image_client(
            [
                make_image_response(
                    402,
                    content_type="application/json",
                    content=b'{"error":"rate limited"}',
                    headers={"Retry-After": "2"},
                ),
                make_image_response(),
            ]
        )
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.settings.image_generation_delay",
                1,
            ),
            patch(
                "app.services.gift_image_service.settings.image_rate_limit_max_retry_delay",
                60,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ) as sleep,
        ):
            image_url = await generate_gift_image("Gift", "A suitable gift.")

        self.assertIsNotNone(image_url)
        self.assertEqual(fake_client.get.await_count, 2)
        sleep.assert_awaited_once_with(3)

    async def test_rate_limit_wait_above_cap_skips_retry(self) -> None:
        fake_client = make_fake_image_client(
            [
                make_image_response(
                    429,
                    content_type="text/plain",
                    content=b"rate limited",
                    headers={"Retry-After": "100"},
                )
            ]
        )
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.settings.image_generation_delay",
                1,
            ),
            patch(
                "app.services.gift_image_service.settings.image_rate_limit_max_retry_delay",
                10,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ) as sleep,
        ):
            image_url = await generate_gift_image("Gift", "A suitable gift.")

        self.assertIsNone(image_url)
        self.assertEqual(fake_client.get.await_count, 1)
        sleep.assert_not_awaited()

    async def test_missing_retry_after_on_402_skips_image(self) -> None:
        fake_client = make_fake_image_client(
            make_image_response(
                402,
                content_type="application/json",
                content=b'{"error":"payment required"}',
            )
        )
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
        ):
            image_url = await generate_gift_image("Gift", "A suitable gift.")

        self.assertIsNone(image_url)
        self.assertEqual(fake_client.get.await_count, 1)

    async def test_503_on_all_attempts_returns_none_after_two_retries(self) -> None:
        fake_client = make_fake_image_client(
            make_image_response(503, content_type="text/plain", content=b"busy")
        )
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ) as sleep,
        ):
            image_url = await generate_gift_image("Gift", "A suitable gift.")

        self.assertIsNone(image_url)
        self.assertEqual(fake_client.get.await_count, 3)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [3, 6])

    async def test_connection_errors_and_timeouts_retry_twice(self) -> None:
        for failure in (
            ConnectError("connection failed"),
            TimeoutException("request timed out"),
        ):
            with self.subTest(failure=type(failure).__name__):
                fake_client = make_fake_image_client(failure)
                with (
                    patch(
                        "app.services.gift_image_service.settings.image_generation_enabled",
                        True,
                    ),
                    patch(
                        "app.services.gift_image_service.httpx.AsyncClient",
                        return_value=fake_client,
                    ),
                    patch(
                        "app.services.gift_image_service.asyncio.sleep",
                        new_callable=AsyncMock,
                    ) as sleep,
                ):
                    image_url = await generate_gift_image(
                        "Gift",
                        "A suitable gift.",
                    )

                self.assertIsNone(image_url)
                self.assertEqual(fake_client.get.await_count, 3)
                self.assertEqual(
                    [call.args[0] for call in sleep.await_args_list],
                    [3, 6],
                )

    async def test_initial_timeout_can_recover_on_retry(self) -> None:
        fake_client = make_fake_image_client(
            [
                TimeoutException("request timed out"),
                make_image_response(),
            ]
        )
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ) as sleep,
        ):
            image_url = await generate_gift_image("Gift", "A suitable gift.")

        self.assertIsNotNone(image_url)
        self.assertEqual(fake_client.get.await_count, 2)
        sleep.assert_awaited_once_with(3)

    async def test_permanent_and_invalid_responses_are_not_retried(self) -> None:
        invalid_responses = [
            make_image_response(400, content_type="text/plain", content=b"invalid"),
            make_image_response(
                content_type="text/html",
                content=b"<html>not an image</html>",
            ),
            make_image_response(content=b""),
            Mock(
                status_code=200,
                headers={"Content-Type": "image/jpeg"},
                content=b"\xff\xd8test-image",
                url="ftp://example.test/gift.jpg",
            ),
        ]
        for invalid_response in invalid_responses:
            with self.subTest(response=type(invalid_response).__name__):
                fake_client = make_fake_image_client(invalid_response)
                with (
                    patch(
                        "app.services.gift_image_service.settings.image_generation_enabled",
                        True,
                    ),
                    patch(
                        "app.services.gift_image_service.httpx.AsyncClient",
                        return_value=fake_client,
                    ),
                    patch(
                        "app.services.gift_image_service.asyncio.sleep",
                        new_callable=AsyncMock,
                    ) as sleep,
                ):
                    image_url = await generate_gift_image(
                        "Gift",
                        "A suitable gift.",
                    )

                self.assertIsNone(image_url)
                self.assertEqual(fake_client.get.await_count, 1)
                sleep.assert_not_awaited()

    async def test_disabled_image_generation_skips_http(self) -> None:
        fake_client = make_fake_image_client([])
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                False,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ) as client_factory,
        ):
            image_url = await generate_gift_image("Gift", "A suitable gift.")

        self.assertIsNone(image_url)
        client_factory.assert_not_called()

    def test_retry_after_parses_seconds_and_rejects_invalid_values(self) -> None:
        self.assertEqual(_parse_retry_after("3"), 3)
        self.assertIsNone(_parse_retry_after("not-a-date"))

    def test_image_prompt_is_product_specific_and_distinct_by_elf(self) -> None:
        practical = build_gift_image_prompt(
            "Garden Tools",
            "A compact set of hand trowels and pruning shears for a gardener.",
            ["Gardening"],
            "practical",
        )
        chaotic = build_gift_image_prompt(
            "Garden Tools",
            "A compact set of hand trowels and pruning shears for a gardener.",
            ["Gardening"],
            "chaotic",
        )

        self.assertIn("Garden Tools", practical)
        self.assertIn("Gardening", practical)
        self.assertIn("photograph", practical)
        self.assertIn("accurate product shape and proportions", practical)
        self.assertIn("readable text", practical)
        self.assertNotEqual(practical, chaotic)


class DebateServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_elf_defends_a_gift_and_challenges_another(self) -> None:
        recommendations = [
            GiftRecommendation.model_validate(
                make_recommendation(elf_type, f"{elf_type.title()} Gift")
            )
            for elf_type in ELF_TYPES
        ]
        groq = QueuedCompletionGroq(
            [
                {
                    "statement": f"{elf_type.title()} Elf's defense fits the recipient.",
                    "challenge_reason": "The competing gift has a tradeoff.",
                }
                for elf_type in ELF_TYPES
            ]
        )

        entries = await DebateService(groq).generate_debate(
            make_request(),
            recommendations,
        )

        self.assertEqual(len(entries), 3)
        self.assertEqual([entry.elf_type for entry in entries], list(ELF_TYPES))
        self.assertEqual(
            [entry.challenged_elf for entry in entries],
            ["chaotic", "practical", "sentimental"],
        )
        self.assertEqual(
            [entry.defending_gift for entry in entries],
            [recommendation.gift_name for recommendation in recommendations],
        )
        self.assertTrue(all(entry.statement and entry.challenge_reason for entry in entries))
        first_payload = json.loads(groq.calls[0][1])
        self.assertEqual(first_payload["recipient"]["budget"], make_request().budget)
        self.assertEqual(first_payload["gift_to_challenge"]["elf_type"], "chaotic")

    async def test_malformed_debate_json_gets_one_correction_attempt(self) -> None:
        recommendations = [
            GiftRecommendation.model_validate(
                make_recommendation(elf_type, f"{elf_type.title()} Gift")
            )
            for elf_type in ELF_TYPES
        ]
        groq = QueuedCompletionGroq(
            [
                "{invalid",
                {
                    "statement": "A concise defense.",
                    "challenge_reason": "A respectful challenge.",
                },
                *[
                    {
                        "statement": "Another concise defense.",
                        "challenge_reason": "Another respectful challenge.",
                    }
                    for _ in ELF_TYPES[1:]
                ],
            ]
        )

        entries = await DebateService(groq).generate_debate(
            make_request(),
            recommendations,
        )

        self.assertEqual(len(entries), 3)
        self.assertEqual(len(groq.calls), 4)


class SantaServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_santa_selects_an_existing_gift_after_reading_all_arguments(self) -> None:
        recommendations = [
            GiftRecommendation.model_validate(
                make_recommendation(elf_type, f"{elf_type.title()} Gift")
            )
            for elf_type in ELF_TYPES
        ]
        debate = make_debate_entries(recommendations)
        groq = QueuedCompletionGroq(
            [make_santa_verdict_content(recommendations)]
        )

        verdict = await SantaService(groq).select_winner(
            make_request(),
            recommendations,
            debate,
            {"practical": 11, "sentimental": 12, "chaotic": 13},
        )

        self.assertEqual(verdict.winning_elf, "sentimental")
        self.assertEqual(verdict.winning_gift_name, "Sentimental Gift")
        self.assertEqual(verdict.winning_gift_id, 12)
        self.assertEqual(len(verdict.why_other_gifts_were_not_selected), 2)
        prompt_data = json.loads(groq.calls[0][1])
        self.assertEqual(len(prompt_data["recommendations"]), 3)
        self.assertEqual(len(prompt_data["elf_arguments"]), 3)
        self.assertEqual(
            {reason.elf_type for reason in verdict.why_other_gifts_were_not_selected},
            {"practical", "chaotic"},
        )

    async def test_santa_cannot_return_a_gift_that_was_not_recommended(self) -> None:
        recommendations = [
            GiftRecommendation.model_validate(
                make_recommendation(elf_type, f"{elf_type.title()} Gift")
            )
            for elf_type in ELF_TYPES
        ]
        invalid_verdict = make_santa_verdict_content(recommendations)
        invalid_verdict["winning_gift_name"] = "Invented Fourth Gift"
        groq = QueuedCompletionGroq([invalid_verdict, invalid_verdict])

        with self.assertRaises(SantaVerdictError):
            await SantaService(groq).select_winner(
                make_request(),
                recommendations,
                make_debate_entries(recommendations),
                {"practical": 11, "sentimental": 12, "chaotic": 13},
            )

        self.assertEqual(len(groq.calls), 2)


class GiftSuggestionMigrationTests(unittest.TestCase):
    def test_adds_image_url_without_losing_existing_rows(self) -> None:
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE TABLE gift_suggestions "
                        "(id INTEGER PRIMARY KEY, gift_name TEXT NOT NULL)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO gift_suggestions (id, gift_name) "
                        "VALUES (1, 'Existing gift')"
                    )
                )

            add_gift_suggestion_image_url(engine)
            add_gift_suggestion_image_url(engine)

            with engine.connect() as connection:
                existing_gift = connection.execute(
                    text(
                        "SELECT id, gift_name, image_url "
                        "FROM gift_suggestions WHERE id = 1"
                    )
                ).one()
            self.assertEqual(existing_gift, (1, "Existing gift", None))
            self.assertIn(
                "image_url",
                {column["name"] for column in inspect(engine).get_columns("gift_suggestions")},
            )
        finally:
            engine.dispose()

    def test_adds_history_fields_without_losing_existing_rows(self) -> None:
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE TABLE gift_suggestions "
                        "(id INTEGER PRIMARY KEY, gift_name TEXT NOT NULL)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO gift_suggestions (id, gift_name) "
                        "VALUES (1, 'Existing gift')"
                    )
                )

            add_gift_suggestion_history_fields(engine)
            add_gift_suggestion_history_fields(engine)

            with engine.connect() as connection:
                existing_gift = connection.execute(
                    text(
                        "SELECT id, gift_name, matched_interests, why_it_is_special "
                        "FROM gift_suggestions WHERE id = 1"
                    )
                ).one()
            self.assertEqual(existing_gift, (1, "Existing gift", None, None))
            self.assertTrue(
                {"matched_interests", "why_it_is_special"}.issubset(
                    {
                        column["name"]
                        for column in inspect(engine).get_columns("gift_suggestions")
                    }
                )
            )
        finally:
            engine.dispose()


class RecommendationEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=self.engine)
        self.session_factory = sessionmaker(
            bind=self.engine,
            class_=Session,
            expire_on_commit=False,
        )

        def override_get_db():
            database = self.session_factory()
            try:
                yield database
            finally:
                database.close()

        class StubElfService:
            async def generate_recommendations(
                self, recipient: RecommendationRequest
            ) -> list[GiftRecommendation]:
                return [
                    GiftRecommendation.model_validate(
                        make_recommendation(elf_type, f"{elf_type.title()} Gift")
                    )
                    for elf_type in ELF_TYPES
                ]

        class StubGiftImageService:
            async def generate_images(
                self,
                recommendations: list[GiftRecommendation],
                database: Session,
            ) -> list[str | None]:
                return [
                    "https://image.pollinations.ai/prompt/"
                    f"{recommendation.elf_type}"
                    for recommendation in recommendations
                ]

        class StubDebateService:
            async def generate_debate(
                self,
                recipient: RecommendationRequest,
                recommendations: list[GiftRecommendation],
            ) -> list[DebateEntry]:
                return make_debate_entries(recommendations)

        class StubSantaService:
            async def select_winner(
                self,
                recipient: RecommendationRequest,
                recommendations: list[GiftRecommendation],
                debate: list[DebateEntry],
                gift_ids_by_elf: dict[str, int],
            ) -> SantaVerdict:
                content = make_santa_verdict_content(recommendations)
                return SantaVerdict(
                    **content,
                    winning_gift_id=gift_ids_by_elf["sentimental"],
                )

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_elf_service] = StubElfService
        app.dependency_overrides[get_gift_image_service] = StubGiftImageService
        app.dependency_overrides[get_debate_service] = StubDebateService
        app.dependency_overrides[get_santa_service] = StubSantaService
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()
        app.dependency_overrides.clear()
        self.engine.dispose()

    def create_recommendation(
        self,
        browser_session_id: str = BROWSER_SESSION_A,
        recipient_name: str = "Father",
    ):
        return self.client.post(
            "/api/gifts/recommend/",
            json=make_api_recommendation_payload(
                browser_session_id,
                recipient_name,
            ),
        )

    def test_saves_one_session_and_all_three_recommendations(self) -> None:
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
                "browser_session_id": BROWSER_SESSION_A,
                "recipient_name": "Father",
                "relationship": "Father",
                "recipient_interests": ["Gardening"],
                "budget": 2000,
                "currency": "INR",
                "occasion": "Christmas",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.json()["recommendations"]), 3)
        self.assertEqual(response.json()["recipient"]["recipient_name"], "Father")
        self.assertEqual(response.json()["debate_status"], "available")
        self.assertEqual(len(response.json()["debate"]), 3)
        self.assertEqual(response.json()["santa_verdict_status"], "available")
        self.assertEqual(response.json()["santa_verdict"]["winning_elf"], "sentimental")
        self.assertEqual(
            response.json()["recommendations"][0]["image_url"],
            "https://image.pollinations.ai/prompt/practical",
        )
        with self.session_factory() as database:
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftSession)),
                1,
            )
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftSuggestion)),
                3,
            )
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftDebateEntry)),
                3,
            )
            self.assertEqual(
                database.scalar(select(func.count()).select_from(SantaVerdictRecord)),
                1,
            )
            saved_verdict = database.scalar(select(SantaVerdictRecord))
            self.assertEqual(saved_verdict.winning_gift_id, 2)
            saved_suggestions = database.scalars(
                select(GiftSuggestion).order_by(GiftSuggestion.id)
            ).all()
            self.assertEqual(
                [suggestion.image_url for suggestion in saved_suggestions],
                [
                    "https://image.pollinations.ai/prompt/practical",
                    "https://image.pollinations.ai/prompt/sentimental",
                    "https://image.pollinations.ai/prompt/chaotic",
                ],
            )
            selected_suggestion = saved_suggestions[1]
            database.add(
                GiftSelection(
                    session_id=selected_suggestion.session_id,
                    selected_gift_id=selected_suggestion.id,
                )
            )
            database.commit()
            saved_selection = database.scalar(select(GiftSelection))
            self.assertEqual(saved_selection.suggestion.gift_name, "Sentimental Gift")

    def test_invalid_budget_is_rejected_before_service_call(self) -> None:
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
                "browser_session_id": BROWSER_SESSION_A,
                "recipient_name": "Father",
                "relationship": "Father",
                "recipient_interests": ["Gardening"],
                "budget": 0,
                "currency": "INR",
                "occasion": "Christmas",
            },
        )

        self.assertEqual(response.status_code, 422)

    def test_missing_recipient_fields_are_rejected(self) -> None:
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
                "recipient_name": " ",
                "relationship": "Father",
                "recipient_interests": [],
                "budget": 2000,
                "currency": "INR",
                "occasion": "Christmas",
            },
        )

        self.assertEqual(response.status_code, 422)

    def test_groq_failure_does_not_save_a_partial_session(self) -> None:
        class FailingElfService:
            async def generate_recommendations(
                self, recipient: RecommendationRequest
            ) -> list[GiftRecommendation]:
                raise GroqRequestError

        app.dependency_overrides[get_elf_service] = FailingElfService
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
                "browser_session_id": BROWSER_SESSION_A,
                "recipient_name": "Father",
                "relationship": "Father",
                "recipient_interests": ["Gardening"],
                "budget": 2000,
                "currency": "INR",
                "occasion": "Christmas",
            },
        )

        self.assertEqual(response.status_code, 502)
        with self.session_factory() as database:
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftSession)),
                0,
            )
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftSuggestion)),
                0,
            )

    def test_unavailable_model_returns_actionable_error(self) -> None:
        class UnavailableModelElfService:
            async def generate_recommendations(
                self, recipient: RecommendationRequest
            ) -> list[GiftRecommendation]:
                raise GroqModelUnavailableError

        app.dependency_overrides[get_elf_service] = UnavailableModelElfService
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
                "browser_session_id": BROWSER_SESSION_A,
                "recipient_name": "Father",
                "relationship": "Father",
                "recipient_interests": ["Gardening"],
                "budget": 2000,
                "currency": "INR",
                "occasion": "Christmas",
            },
        )

        self.assertEqual(response.status_code, 502)
        self.assertIn("model is unavailable", response.json()["detail"])

    def test_missing_image_urls_do_not_fail_recommendation_request(self) -> None:
        class NoImagesAvailable:
            async def generate_images(
                self,
                recommendations: list[GiftRecommendation],
                database: Session,
            ) -> list[str | None]:
                return [None] * len(recommendations)

        app.dependency_overrides[get_gift_image_service] = NoImagesAvailable
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
                "browser_session_id": BROWSER_SESSION_A,
                "recipient_name": "Father",
                "relationship": "Father",
                "recipient_interests": ["Gardening"],
                "budget": 2000,
                "currency": "INR",
                "occasion": "Christmas",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            [item["image_url"] for item in response.json()["recommendations"]],
            [None, None, None],
        )

    def test_debate_failure_preserves_recommendations_without_inventing_winner(
        self,
    ) -> None:
        class FailingDebateService:
            async def generate_debate(
                self,
                recipient: RecommendationRequest,
                recommendations: list[GiftRecommendation],
            ) -> list[DebateEntry]:
                raise DebateGenerationError

        app.dependency_overrides[get_debate_service] = FailingDebateService
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
                "browser_session_id": BROWSER_SESSION_A,
                "recipient_name": "Father",
                "relationship": "Father",
                "recipient_interests": ["Gardening"],
                "budget": 2000,
                "currency": "INR",
                "occasion": "Christmas",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.json()["recommendations"]), 3)
        self.assertEqual(response.json()["debate"], [])
        self.assertEqual(response.json()["debate_status"], "unavailable")
        self.assertIsNone(response.json()["santa_verdict"])
        self.assertEqual(response.json()["santa_verdict_status"], "unavailable")
        with self.session_factory() as database:
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftSuggestion)),
                3,
            )

    def test_santa_failure_keeps_recommendations_and_debate(self) -> None:
        class FailingSantaService:
            async def select_winner(
                self,
                recipient: RecommendationRequest,
                recommendations: list[GiftRecommendation],
                debate: list[DebateEntry],
                gift_ids_by_elf: dict[str, int],
            ) -> SantaVerdict:
                raise SantaVerdictError

        app.dependency_overrides[get_santa_service] = FailingSantaService
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
                "browser_session_id": BROWSER_SESSION_A,
                "recipient_name": "Father",
                "relationship": "Father",
                "recipient_interests": ["Gardening"],
                "budget": 2000,
                "currency": "INR",
                "occasion": "Christmas",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.json()["recommendations"]), 3)
        self.assertEqual(len(response.json()["debate"]), 3)
        self.assertEqual(response.json()["debate_status"], "available")
        self.assertIsNone(response.json()["santa_verdict"])
        self.assertEqual(response.json()["santa_verdict_status"], "unavailable")
        with self.session_factory() as database:
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftDebateEntry)),
                3,
            )
            self.assertEqual(
                database.scalar(select(func.count()).select_from(SantaVerdictRecord)),
                0,
            )

    def test_history_is_paginated_and_isolated_by_browser_session(self) -> None:
        first_a = self.create_recommendation(BROWSER_SESSION_A, "Father")
        second_a = self.create_recommendation(BROWSER_SESSION_A, "Mother")
        only_b = self.create_recommendation(BROWSER_SESSION_B, "Brother")
        self.assertEqual(
            [first_a.status_code, second_a.status_code, only_b.status_code],
            [201, 201, 201],
        )

        page_one = self.client.get(
            f"/api/gifts/history/{BROWSER_SESSION_A}",
            params={"limit": 1, "offset": 0},
        )
        page_two = self.client.get(
            f"/api/gifts/history/{BROWSER_SESSION_A}",
            params={"limit": 1, "offset": 1},
        )
        history_b = self.client.get(f"/api/gifts/history/{BROWSER_SESSION_B}")

        self.assertEqual(page_one.status_code, 200)
        self.assertEqual(page_one.json()["browser_session_id"], BROWSER_SESSION_A)
        self.assertEqual(page_one.json()["total"], 2)
        self.assertEqual(len(page_one.json()["items"]), 1)
        self.assertEqual(
            page_one.json()["items"][0]["session_id"],
            second_a.json()["session_id"],
        )
        self.assertEqual(
            page_two.json()["items"][0]["session_id"],
            first_a.json()["session_id"],
        )
        self.assertEqual(history_b.json()["total"], 1)
        self.assertEqual(
            history_b.json()["items"][0]["session_id"],
            only_b.json()["session_id"],
        )
        self.assertEqual(
            page_one.json()["items"][0]["number_of_recommendations"],
            3,
        )

    def test_history_detail_returns_saved_ai_data_and_selection(self) -> None:
        created = self.create_recommendation()
        session_id = created.json()["session_id"]
        detail_url = f"/api/gifts/history/{BROWSER_SESSION_A}/{session_id}"

        detail = self.client.get(detail_url)

        self.assertEqual(detail.status_code, 200)
        detail_data = detail.json()
        self.assertEqual(detail_data["recipient_name"], "Father")
        self.assertEqual(detail_data["recipient_interests"], ["Gardening"])
        self.assertEqual(len(detail_data["recommendations"]), 3)
        self.assertEqual(
            detail_data["recommendations"][0]["image_url"],
            "https://image.pollinations.ai/prompt/practical",
        )
        self.assertEqual(
            detail_data["recommendations"][0]["matched_interests"],
            ["Gardening"],
        )
        self.assertEqual(
            detail_data["recommendations"][0]["why_it_is_special"],
            "It is tailored to the recipient.",
        )
        self.assertEqual(len(detail_data["debate"]), 3)
        self.assertEqual(
            detail_data["debate"][0]["defending_gift"],
            "Practical Gift",
        )
        self.assertEqual(
            detail_data["santa_verdict"]["winning_elf"],
            "sentimental",
        )
        self.assertIsNone(detail_data["selection"])

        with self.session_factory() as database:
            saved_suggestions = database.scalars(
                select(GiftSuggestion)
                .where(GiftSuggestion.session_id == session_id)
                .order_by(GiftSuggestion.id)
            ).all()
            selected_gift_id = saved_suggestions[1].id
        selection_request = {
            "browser_session_id": BROWSER_SESSION_A,
            "selected_gift_id": selected_gift_id,
        }
        first_selection = self.client.post(
            f"/api/gifts/{session_id}/select",
            json=selection_request,
        )
        repeated_selection = self.client.post(
            f"/api/gifts/{session_id}/select",
            json=selection_request,
        )
        self.assertEqual(first_selection.status_code, 200)
        self.assertEqual(
            first_selection.json()["selected_gift_name"],
            "Sentimental Gift",
        )
        self.assertEqual(
            repeated_selection.json()["id"],
            first_selection.json()["id"],
        )
        self.assertEqual(
            repeated_selection.json()["selected_at"],
            first_selection.json()["selected_at"],
        )
        with self.session_factory() as database:
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftSelection)),
                1,
            )

        selected_detail = self.client.get(detail_url)
        self.assertEqual(
            selected_detail.json()["selection"]["selected_gift_id"],
            selected_gift_id,
        )
        self.assertEqual(
            selected_detail.json()["selection"]["selected_gift_name"],
            "Sentimental Gift",
        )
        history = self.client.get(f"/api/gifts/history/{BROWSER_SESSION_A}")
        self.assertEqual(
            history.json()["items"][0]["selected_gift_id"],
            selected_gift_id,
        )

    def test_history_and_selection_enforce_browser_and_gift_ownership(self) -> None:
        session_a = self.create_recommendation(BROWSER_SESSION_A)
        session_b = self.create_recommendation(BROWSER_SESSION_B)
        session_a_id = session_a.json()["session_id"]
        with self.session_factory() as database:
            session_a_gift_id = database.scalar(
                select(GiftSuggestion.id)
                .where(GiftSuggestion.session_id == session_a_id)
                .order_by(GiftSuggestion.id)
                .limit(1)
            )
            session_b_gift_id = database.scalar(
                select(GiftSuggestion.id)
                .where(GiftSuggestion.session_id == session_b.json()["session_id"])
                .order_by(GiftSuggestion.id)
                .limit(1)
            )
        private_detail = self.client.get(
            f"/api/gifts/history/{BROWSER_SESSION_B}/{session_a_id}"
        )
        foreign_selection = self.client.post(
            f"/api/gifts/{session_a_id}/select",
            json={
                "browser_session_id": BROWSER_SESSION_B,
                "selected_gift_id": session_a_gift_id,
            },
        )
        unrelated_gift_selection = self.client.post(
            f"/api/gifts/{session_a_id}/select",
            json={
                "browser_session_id": BROWSER_SESSION_A,
                "selected_gift_id": session_b_gift_id,
            },
        )

        self.assertEqual(private_detail.status_code, 404)
        self.assertEqual(foreign_selection.status_code, 404)
        self.assertEqual(unrelated_gift_selection.status_code, 404)

    def test_history_handles_empty_and_invalid_identifiers(self) -> None:
        empty_history = self.client.get(
            "/api/gifts/history/33333333-3333-4333-8333-333333333333"
        )
        invalid_browser_id = self.client.get("/api/gifts/history/not-a-uuid")
        missing_session = self.client.get(
            f"/api/gifts/history/{BROWSER_SESSION_A}/999"
        )
        invalid_session_id = self.client.get(
            f"/api/gifts/history/{BROWSER_SESSION_A}/not-an-id"
        )
        invalid_selection_body = self.client.post(
            "/api/gifts/1/select",
            json={"browser_session_id": "not-a-uuid", "selected_gift_id": 1},
        )
        invalid_creation_body = self.client.post(
            "/api/gifts/recommend/",
            json=make_api_recommendation_payload("not-a-uuid"),
        )
        missing_creation_id = make_api_recommendation_payload()
        missing_creation_id.pop("browser_session_id")
        missing_creation_response = self.client.post(
            "/api/gifts/recommend/",
            json=missing_creation_id,
        )

        self.assertEqual(empty_history.status_code, 200)
        self.assertEqual(empty_history.json(), {
            "browser_session_id": "33333333-3333-4333-8333-333333333333",
            "total": 0,
            "items": [],
        })
        self.assertEqual(invalid_browser_id.status_code, 422)
        self.assertEqual(missing_session.status_code, 404)
        self.assertEqual(invalid_session_id.status_code, 422)
        self.assertEqual(invalid_selection_body.status_code, 422)
        self.assertEqual(invalid_creation_body.status_code, 422)
        self.assertEqual(missing_creation_response.status_code, 422)

    def test_history_survives_reopening_the_sqlite_database(self) -> None:
        with TemporaryDirectory() as temporary_directory:
            database_url = URL.create(
                "sqlite",
                database=str(Path(temporary_directory) / "gift-history.sqlite"),
            )
            first_engine = create_engine(
                database_url,
                connect_args={"check_same_thread": False},
            )
            Base.metadata.create_all(bind=first_engine)
            first_factory = sessionmaker(
                bind=first_engine,
                class_=Session,
                expire_on_commit=False,
            )

            def override_first_database():
                database = first_factory()
                try:
                    yield database
                finally:
                    database.close()

            app.dependency_overrides[get_db] = override_first_database
            first_client = TestClient(app)
            try:
                created = first_client.post(
                    "/api/gifts/recommend/",
                    json=make_api_recommendation_payload(),
                )
                self.assertEqual(created.status_code, 201)
                session_id = created.json()["session_id"]
            finally:
                first_client.close()
                first_engine.dispose()

            reopened_engine = create_engine(
                database_url,
                connect_args={"check_same_thread": False},
            )
            reopened_factory = sessionmaker(
                bind=reopened_engine,
                class_=Session,
                expire_on_commit=False,
            )

            def override_reopened_database():
                database = reopened_factory()
                try:
                    yield database
                finally:
                    database.close()

            app.dependency_overrides[get_db] = override_reopened_database
            reopened_client = TestClient(app)
            try:
                response = reopened_client.get(
                    f"/api/gifts/history/{BROWSER_SESSION_A}/{session_id}"
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.json()["recommendations"]), 3)
                self.assertEqual(len(response.json()["debate"]), 3)
                self.assertEqual(
                    response.json()["santa_verdict"]["winning_elf"],
                    "sentimental",
                )
            finally:
                reopened_client.close()
                reopened_engine.dispose()

    def test_identical_gifts_reuse_image_cache_across_browser_sessions(self) -> None:
        fake_client = make_fake_image_client(
            [
                make_image_response(url=f"https://image.pollinations.ai/prompt/{index}")
                for index in range(3)
            ]
        )

        class DatabaseBackedImageService:
            async def generate_images(
                self,
                recommendations: list[GiftRecommendation],
                database: Session,
            ) -> list[str | None]:
                return await GiftImageService().generate_images(
                    recommendations,
                    database,
                )

        app.dependency_overrides[get_gift_image_service] = DatabaseBackedImageService
        with (
            patch(
                "app.services.gift_image_service.settings.image_generation_enabled",
                True,
            ),
            patch(
                "app.services.gift_image_service.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.services.gift_image_service.asyncio.sleep",
                new_callable=AsyncMock,
            ),
        ):
            first_browser = self.create_recommendation(BROWSER_SESSION_A)
            second_browser = self.create_recommendation(BROWSER_SESSION_B)

        self.assertEqual(first_browser.status_code, 201)
        self.assertEqual(second_browser.status_code, 201)
        first_urls = [
            item["image_url"] for item in first_browser.json()["recommendations"]
        ]
        second_urls = [
            item["image_url"] for item in second_browser.json()["recommendations"]
        ]
        self.assertEqual(first_urls, second_urls)
        self.assertEqual(fake_client.get.await_count, 3)
        with self.session_factory() as database:
            self.assertEqual(
                database.scalar(select(func.count()).select_from(GiftImageCache)),
                3,
            )


if __name__ == "__main__":
    unittest.main()
