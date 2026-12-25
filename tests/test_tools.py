import asyncio
import json
from dataclasses import replace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.llm.groq import GroqProvider
from app.llm.provider import (
    Completion, ProviderError, TokenUsage, ToolCall, ToolRequest, ToolResult,
)
from app.services.agent_loop import MAX_ITERATIONS, MAX_TOOL_CALLS, run_agent
from app.tools import dispatcher
from app.tools.dispatcher import ToolError, dispatch
from app.tools.registry import TABLETALK_TOOLS, TOOLS

pytestmark = pytest.mark.asyncio
HOURS = "get_restaurant_hours"
DETAILS = "get_restaurant_details"
USAGE = TokenUsage(4, 1, 5)
PROMPT = [{"role": "user", "content": "Hours and cuisine?"}]


class FakeProvider:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.requests = []

    async def generate_with_tools(self, messages, tools):
        self.requests.append((messages.copy(), tools))
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


async def test_two_rounds_correlate_results_and_sum_usage():
    hours = ToolRequest((ToolCall("a", HOURS, '{"day":"monday"}'),), USAGE)
    details = ToolRequest((ToolCall("b", DETAILS, "{}"),), USAGE)
    fake = FakeProvider(hours, details, Completion("Closed on Mondays.", USAGE))
    reply = await run_agent(fake, PROMPT, TABLETALK_TOOLS)
    assert reply == Completion("Closed on Mondays.", TokenUsage(12, 3, 15))
    messages, definitions = fake.requests[-1]
    assert {d.name for d in definitions} == TABLETALK_TOOLS
    assert all(d.parameters["additionalProperties"] is False for d in definitions)
    assert messages[1] == hours and messages[3] == details
    assert messages[2].call_id == "a" and messages[2].output["hours"] == {"monday": "Closed"}
    assert messages[4].call_id == "b" and "fictional" in messages[4].output["restaurant"]
    assert len(PROMPT) == 1


async def test_multiple_calls_in_one_round():
    request = ToolRequest((ToolCall("a", DETAILS, "{}"), ToolCall("b", HOURS, "{}")))
    fake = FakeProvider(request, Completion("Details", USAGE))
    reply = await run_agent(fake, PROMPT, TABLETALK_TOOLS)
    assert reply.usage is None
    assert [r.call_id for r in fake.requests[-1][0][2:]] == ["a", "b"]


@pytest.mark.parametrize("name,args", [
    ("book_table", "{}"),
    (HOURS, "not JSON"),
    (HOURS, '["monday"]'),
    (HOURS, '{"day":"tomorrow"}'),
    (HOURS, '{"day":42}'),
    (DETAILS, '{"unexpected":true}'),
])
async def test_rejected_calls_stop_the_loop(name, args):
    fake = FakeProvider(ToolRequest((ToolCall("a", name, args),)))
    with pytest.raises(ToolError):
        await run_agent(fake, PROMPT, TABLETALK_TOOLS)
    assert len(fake.requests) == 1


async def test_allowlist_enforced_even_for_registered_tools(monkeypatch):
    handler = AsyncMock()
    monkeypatch.setitem(TOOLS, DETAILS, replace(TOOLS[DETAILS], handler=handler))
    fake = FakeProvider(ToolRequest((ToolCall("a", DETAILS, "{}"),)))
    with pytest.raises(ToolError):
        await run_agent(fake, PROMPT, frozenset({HOURS}))
    assert [t.name for t in fake.requests[0][1]] == [HOURS]
    handler.assert_not_awaited()


async def test_iteration_limit():
    fake = FakeProvider(*[
        ToolRequest((ToolCall(str(i), HOURS, "{}"),)) for i in range(MAX_ITERATIONS)
    ])
    with pytest.raises(ToolError, match="limit"):
        await run_agent(fake, PROMPT, TABLETALK_TOOLS)
    assert len(fake.requests) == MAX_ITERATIONS


async def test_oversized_batch_and_duplicate_ids():
    calls = tuple(ToolCall(str(i), DETAILS, "{}") for i in range(MAX_TOOL_CALLS + 1))
    for batch in (calls, (calls[0], calls[0]), ()):
        with pytest.raises(ToolError):
            await run_agent(FakeProvider(ToolRequest(batch)), PROMPT, TABLETALK_TOOLS)


async def test_timeout_cancels_handler(monkeypatch):
    cancelled = asyncio.Event()

    async def slow():
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()

    monkeypatch.setitem(TOOLS, DETAILS, replace(TOOLS[DETAILS], handler=slow))
    monkeypatch.setattr(settings, "tool_timeouts", {DETAILS: 0.01})
    with pytest.raises(TimeoutError):
        await dispatch(DETAILS, "{}", TABLETALK_TOOLS)
    assert cancelled.is_set()


async def test_provider_failure_after_tool():
    fake = FakeProvider(ToolRequest((ToolCall("a", HOURS, "{}"),)), ProviderError())
    with pytest.raises(ProviderError):
        await run_agent(fake, PROMPT, TABLETALK_TOOLS)
    assert isinstance(fake.requests[-1][0][-1], ToolResult)


async def test_groq_wire_format(monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", SecretStr("offline-only"))
    monkeypatch.setattr(settings, "groq_model", "test-model")
    sent = []
    call = {"id": "a", "type": "function", "function": {"name": DETAILS, "arguments": "{}"}}

    async def send(self, request, **kwargs):
        sent.append(json.loads(request.content))
        first = len(sent) == 1
        message = {"tool_calls": [call]} if first else {"content": "Coastal Indian"}
        return httpx.Response(200, request=request, json={
            "id": "test", "object": "chat.completion", "created": 1, "model": "test-model",
            "choices": [{"index": 0, "finish_reason": "tool_calls" if first else "stop",
                         "message": {"role": "assistant", **message}}],
        })

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    answer = await run_agent(GroqProvider(), PROMPT, TABLETALK_TOOLS)
    assert answer.content == "Coastal Indian"
    assert {tool["function"]["name"] for tool in sent[0]["tools"]} == TABLETALK_TOOLS
    assistant, result = sent[1]["messages"][-2:]
    assert assistant["tool_calls"] == [call]
    assert result["role"] == "tool" and result["tool_call_id"] == "a"
    assert json.loads(result["content"])["cuisine"] == "Coastal Indian"

async def test_unexecuted_reservation_claim_is_never_published():
    invented = "Pending reservation 88635916-e8d8-4a1a-aace-f932744846cb"
    fake = FakeProvider(Completion(invented), Completion(invented))
    answer = await run_agent(fake, PROMPT, TABLETALK_TOOLS, object())
    assert "haven't verified" in answer.content
    assert "88635916" not in answer.content


@pytest.mark.parametrize("result,expected", [
    ({"id": "backend-id", "status": "pending"}, "Reservation backend-id is pending"),
    ({"error": "No suitable table available"}, "could not complete"),
])
async def test_preparation_returns_only_dispatch_outcome(monkeypatch, result, expected):
    handler = AsyncMock(return_value=result)
    monkeypatch.setattr("app.services.agent_loop.dispatch", handler)
    fake = FakeProvider(ToolRequest((ToolCall("call", "prepare_reservation", "{}"),)))
    answer = await run_agent(fake, PROMPT, TABLETALK_TOOLS, object())
    handler.assert_awaited_once()
    assert expected in answer.content

@pytest.mark.parametrize("failure", [False, True])
async def test_booking_draft_across_turns_and_correction(monkeypatch, failure):
    history = []
    backend = AsyncMock(return_value={"error": "No suitable table available"} if failure
                        else {"id": "backend-id", "status": "pending"})
    monkeypatch.setattr("app.services.agent_loop.dispatch", backend)
    for user, size, day, clock, question in [
        ("Book a table", None, None, None, "party size, date and time"),
        ("For 6 people", 6, None, None, "date and time"),
        ("January 5 2030", 6, "2030-01-05", None, "What time"),
        ("Actually for 4 at 11 AM", 4, "2030-01-05", "11:00", None),
    ]:
        history.append({"role": "user", "content": user})
        draft = dict(intent="book", party_size=size, local_date=day, local_time=clock)
        fake = FakeProvider()
        fake.generate = AsyncMock(return_value=Completion(json.dumps(draft)))
        answer = await run_agent(fake, history,
                                 TABLETALK_TOOLS, object())
        if question:
            assert question in answer.content
            backend.assert_not_awaited()
        history.append({"role": "assistant", "content": answer.content})
    backend.assert_awaited_once()
    name, args, *_ = backend.await_args.args
    assert name == "prepare_reservation" and json.loads(args)["party_size"] == 4
    assert ("No suitable table" if failure else "backend-id is pending") in answer.content
