from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict


class ChatMessage(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class Completion:
    content: str
    usage: TokenUsage | None = None


@dataclass(frozen=True)
class StreamChunk:
    text: str = ""
    usage: TokenUsage | None = None


class LLMProvider(Protocol):
    async def generate(self, messages: list[ChatMessage]) -> Completion: ...

    def stream(self, messages: list[ChatMessage]) -> AsyncGenerator[StreamChunk, None]:
        """Exhaust normally only after a complete reply. Raise on interruption."""
        ...


class ProviderError(Exception):
    """A generation failure with no provider-specific details for the client."""


class ProviderNotConfigured(ProviderError):
    pass


class ProviderRateLimited(ProviderError):
    pass
