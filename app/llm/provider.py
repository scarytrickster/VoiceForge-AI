from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict

from app.tools.registry import ToolDefinition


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
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ToolRequest:
    calls: tuple[ToolCall, ...]
    usage: TokenUsage | None = None


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    output: dict


TurnMessage = ChatMessage | ToolRequest | ToolResult


@dataclass(frozen=True)
class StreamChunk:
    text: str = ""
    usage: TokenUsage | None = None


class LLMProvider(Protocol):
    async def generate(self, messages: list[ChatMessage]) -> Completion: ...

    async def generate_with_tools(
        self, messages: list[TurnMessage], tools: list[ToolDefinition]
    ) -> Completion | ToolRequest: ...

    async def stream_tool_round(
        self, messages: list[TurnMessage], tools: list[ToolDefinition]
    ) -> Completion | ToolRequest: ...

    def stream(self, messages: list[ChatMessage]) -> AsyncGenerator[StreamChunk, None]:
        """Exhaust normally only after a complete reply. Raise on interruption."""
        ...


class ProviderError(Exception):
    """A generation failure with no provider-specific details for the client."""


class ProviderNotConfigured(ProviderError):
    pass


class ProviderRateLimited(ProviderError):
    pass
