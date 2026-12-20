from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager

from groq import APIStatusError, APITimeoutError, AsyncGroq, RateLimitError
from groq.types.completion_usage import CompletionUsage

from app.core.config import settings
from app.llm.provider import (
    ChatMessage,
    Completion,
    ProviderError,
    ProviderNotConfigured,
    ProviderRateLimited,
    StreamChunk,
    TokenUsage,
)


def _usage(usage: CompletionUsage | None) -> TokenUsage | None:
    if usage is None:
        return None
    return TokenUsage(usage.prompt_tokens, usage.completion_tokens, usage.total_tokens)


def _api_key() -> str:
    secret = settings.groq_api_key
    if not secret or not secret.get_secret_value().strip() or not settings.groq_model.strip():
        raise ProviderNotConfigured
    return secret.get_secret_value().strip()


class GroqProvider:
    @asynccontextmanager
    async def _client(self) -> AsyncIterator[AsyncGroq]:
        key = _api_key()

        try:
            async with AsyncGroq(
                api_key=key, timeout=25.0, max_retries=0
            ) as client:
                yield client
        except RateLimitError:
            raise ProviderRateLimited from None
        except APITimeoutError:
            raise TimeoutError from None
        except APIStatusError as exc:
            if exc.status_code in (401, 403, 404):
                raise ProviderNotConfigured from None
            raise ProviderError from None
        except Exception:
            # Malformed responses and SDK exceptions may contain sensitive data.
            raise ProviderError from None

    async def generate(self, messages: list[ChatMessage]) -> Completion:
        async with self._client() as client:
            result = await client.chat.completions.create(
                model=settings.groq_model.strip(), messages=messages, max_completion_tokens=1024
            )
            choice = result.choices[0]
            content = choice.message.content
            if choice.finish_reason != "stop" or not isinstance(content, str):
                raise ProviderError
            return Completion(content=content, usage=_usage(result.usage))

    def stream(self, messages: list[ChatMessage]) -> AsyncGenerator[StreamChunk, None]:
        # Run configuration validation before StreamingResponse sends HTTP headers.
        _api_key()
        return self._stream(messages)

    async def _stream(self, messages: list[ChatMessage]) -> AsyncGenerator[StreamChunk, None]:
        async with self._client() as client:
            upstream = await client.chat.completions.create(
                model=settings.groq_model.strip(), messages=messages, max_completion_tokens=1024,
                stream=True,
            )
            stopped = False
            async with upstream:
                async for chunk in upstream:
                    usage = _usage(chunk.usage or (chunk.x_groq and chunk.x_groq.usage))
                    text = ""
                    if chunk.choices:
                        choice = chunk.choices[0]
                        if stopped or choice.finish_reason not in (None, "stop"):
                            raise ProviderError
                        stopped = choice.finish_reason == "stop"
                        text = choice.delta.content or ""
                    if text or usage:
                        yield StreamChunk(text=text, usage=usage)
            if not stopped:
                raise ProviderError
