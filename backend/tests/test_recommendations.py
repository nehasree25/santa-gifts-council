"""Focused tests for elf output validation and recommendation persistence."""

import json
import unittest
from collections import deque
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
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.connection import Base, get_db
from app.database.migrations import add_gift_suggestion_image_url
from app.main import app
from app.models.gift_session import GiftSession
from app.models.gift_suggestion import GiftSuggestion
from app.routers.recommendation import get_elf_service, get_gift_image_service
from app.schemas.recommendation import (
    GiftRecommendation,
    RecommendationRequest,
)
from app.services.elf_service import (
    ELF_TYPES,
    ElfService,
    RecommendationGenerationError,
)
from app.services.gift_image_service import (
    GiftImageService,
    _parse_retry_after,
    build_gift_image_prompt,
    generate_gift_image,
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


def make_request() -> RecommendationRequest:
    return RecommendationRequest(
        recipient_name="Father",
        relationship="Father",
        recipient_interests=["Gardening", "Reading", "Technology"],
        budget=2000,
        currency="INR",
        occasion="Christmas",
        additional_preferences="Useful and personalized gifts.",
    )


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
        self.assertEqual(fake_client.get.await_count, 3)
        request_urls = [
            unquote(call.args[0])
            for call in fake_client.get.await_args_list
        ]
        self.assertIn("Practical Gift", request_urls[0])
        self.assertIn("Sentimental Gift", request_urls[1])
        self.assertIn("Chaotic Gift", request_urls[2])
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
                        "Gift",
                        "A suitable gift.",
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
            "Useful for a gardener.",
            gift_category="Gardening",
            elf_type="practical",
        )
        chaotic = build_gift_image_prompt(
            "Garden Tools",
            "Useful for a gardener.",
            gift_category="Gardening",
            elf_type="chaotic",
        )

        self.assertIn("Garden Tools", practical)
        self.assertIn("Gardening", practical)
        self.assertIn("No text, watermark, logo", practical)
        self.assertNotEqual(practical, chaotic)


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
                self, recommendations: list[GiftRecommendation]
            ) -> list[str | None]:
                return [
                    "https://image.pollinations.ai/prompt/"
                    f"{recommendation.elf_type}"
                    for recommendation in recommendations
                ]

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_elf_service] = StubElfService
        app.dependency_overrides[get_gift_image_service] = StubGiftImageService
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self.client.close()
        app.dependency_overrides.clear()
        self.engine.dispose()

    def test_saves_one_session_and_all_three_recommendations(self) -> None:
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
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

    def test_invalid_budget_is_rejected_before_service_call(self) -> None:
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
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
                self, recommendations: list[GiftRecommendation]
            ) -> list[str | None]:
                return [None] * len(recommendations)

        app.dependency_overrides[get_gift_image_service] = NoImagesAvailable
        response = self.client.post(
            "/api/gifts/recommend/",
            json={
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


if __name__ == "__main__":
    unittest.main()
