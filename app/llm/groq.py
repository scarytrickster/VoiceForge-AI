import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict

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
    ToolCall,
    ToolRequest,
    ToolResult,
    TurnMessage,
)
from app.tools.registry import ToolDefinition


def _wire_message(message: TurnMessage) -> dict:
    if isinstance(message, ToolRequest):
        return {
            "role": "assistant",
            "tool_calls": [
                {"id": call.id, "type": "function",
                 "function": {"name": call.name, "arguments": call.arguments}}
                for call in message.calls
            ],
        }
    if isinstance(message, ToolResult):
        return {
            "role": "tool",
            "tool_call_id": message.call_id,
            "content": json.dumps(message.output, ensure_ascii=False),
        }
    return dict(message)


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

    async def generate_with_tools(
        self, messages: list[TurnMessage], tools: list[ToolDefinition]
    ) -> Completion | ToolRequest:
        async with self._client() as client:
            result = await client.chat.completions.create(
                model=settings.groq_model.strip(),
                messages=[_wire_message(message) for message in messages],
                tools=[{"type": "function", "function": asdict(tool)} for tool in tools],
                tool_choice="auto",
                max_completion_tokens=1024,
            )
            choice = result.choices[0]
            usage = _usage(result.usage)
            calls = choice.message.tool_calls
            if choice.finish_reason == "tool_calls" and calls:
                parsed = []
                for call in calls:
                    if call.type != "function" or not all(
                        isinstance(value, str) and value.strip()
                        for value in (call.id, call.function.name, call.function.arguments)
                    ):
                        raise ProviderError
                    parsed.append(ToolCall(call.id, call.function.name, call.function.arguments))
                return ToolRequest(tuple(parsed), usage)
            content = choice.message.content
            if choice.finish_reason != "stop" or calls or not isinstance(content, str):
                raise ProviderError
            return Completion(content, usage)

    async def stream_tool_round(self, messages, tools) -> Completion | ToolRequest:
        content = []
        parts: dict[int, list[str]] = {}
        finish = usage = None
        async with self._client() as client:
            upstream = await client.chat.completions.create(
                model=settings.groq_model.strip(), messages=[_wire_message(m) for m in messages],
                tools=[{"type": "function", "function": asdict(t)} for t in tools],
                tool_choice="auto", stream=True, max_completion_tokens=1024,
            )
            async with upstream:
                async for chunk in upstream:
                    usage = _usage(chunk.usage or (chunk.x_groq and chunk.x_groq.usage)) or usage
                    for choice in chunk.choices:
                        if finish or choice.index != 0:
                            raise ProviderError
                        if choice.delta.content:
                            content.append(choice.delta.content)
                        for fragment in choice.delta.tool_calls or ():
                            fields = parts.setdefault(fragment.index, ["", "", ""])
                            fields[0] += fragment.id or ""
                            if fragment.function:
                                fields[1] += fragment.function.name or ""
                                fields[2] += fragment.function.arguments or ""
                        finish = choice.finish_reason
        if finish == "stop" and not parts:
            return Completion("".join(content), usage)  # Parsed internally; never emitted as a delta.
        if finish != "tool_calls" or not parts or sorted(parts) != list(range(len(parts))):
            raise ProviderError
        calls = tuple(ToolCall(*parts[i]) for i in sorted(parts))
        if any(not all(parts[i]) for i in parts):
            raise ProviderError
        return ToolRequest(calls, usage)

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
