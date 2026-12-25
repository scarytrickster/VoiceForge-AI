from datetime import datetime
from contextlib import aclosing
from dataclasses import dataclass

from pydantic import ValidationError

from app.services.booking_draft import BookingDraft, collecting_booking
from app.core.restaurant import LOCAL_ZONE
from app.core.timing import timing
from app.llm.provider import ChatMessage, Completion, LLMProvider, TokenUsage, ToolCall, ToolRequest, ToolResult, TurnMessage
from app.tools.dispatcher import ToolError, dispatch, validate_call
from app.tools.registry import TOOLS
from app.tools.reservations import ToolContext

MAX_ITERATIONS = 5
MAX_TOOL_CALLS = 6


@dataclass(frozen=True)
class ToolProgress:
    event: str
    tool: str
    ok: bool | None = None


async def run_agent(
    provider: LLMProvider, messages: list[ChatMessage], allowed: frozenset[str],
    context: ToolContext | None = None,
) -> Completion:
    async with aclosing(agent_steps(provider, messages, allowed, context)) as steps:
        async for step in steps:
            if isinstance(step, Completion):
                return step
    raise ToolError("Missing completion")


async def agent_steps(
    provider: LLMProvider, messages: list[ChatMessage], allowed: frozenset[str],
    context: ToolContext | None = None,
    *, streaming: bool = False,
):
    """Keep intermediate requests and results private to this single turn."""
    history: list[TurnMessage] = list(messages)
    facts: list[str] = []
    prompted = False
    definitions = [TOOLS[name].definition() for name in sorted(allowed)]
    failed_calls: set[tuple[str, str]] = set()
    seen_ids: set[str] = set()
    total: TokenUsage | None = TokenUsage(0, 0, 0)
    for iteration in range(MAX_ITERATIONS):
        with timing("llm", iteration=iteration + 1):
            generate = provider.stream_tool_round if streaming else provider.generate_with_tools
            if context is not None and iteration == 0 and collecting_booking(messages):
                reply = await provider.generate([*messages, {"role": "system", "content": (
                    "Return ONLY the current booking draft as JSON with keys intent "
                    "(book or availability), party_size, local_date and local_time. "
                    "Use prior turns and latest corrections. Use null for missing or ambiguous "
                    "details; never guess. If customer changed topics return {}."
                )}])
            else:
                reply = await generate(history, definitions)
        if total is not None and reply.usage is not None:
            total = TokenUsage(
                total.prompt_tokens + reply.usage.prompt_tokens,
                total.completion_tokens + reply.usage.completion_tokens,
                total.total_tokens + reply.usage.total_tokens,
            )
        else:
            total = None  # Do not report a partial count as the full cost.
        if context is not None and not facts and isinstance(reply, Completion):
            try:
                draft = BookingDraft.model_validate_json(reply.content, strict=True)
            except ValidationError:
                pass  # Unstructured model prose still goes through the grounding guard.
            else:
                question = draft.question()
                if question:
                    yield Completion(question, total)
                    return
                name = "prepare_reservation" if draft.intent == "book" else "check_availability"
                reply = ToolRequest((ToolCall(f"draft-{iteration}", name, draft.arguments()),))
        if isinstance(reply, Completion):
            if context is None:
                yield Completion(reply.content, total)
                return
            if not facts and not prompted and iteration + 1 < MAX_ITERATIONS:
                prompted = True
                history.append({"role": "system", "content": (
                    "Use the appropriate tool now. If the customer requested a booking "
                    "and supplied the slot and party size, call prepare_reservation. "
                    "Do not invent missing inputs."
                )})
                continue
            yield Completion(" ".join(facts) or (
                "I haven't verified a reservation. For a new request, what date, "
                "time and party size would you like? For a status lookup, share the reservation ID."
            ), total)
            return

        if iteration == MAX_ITERATIONS - 1 or len(seen_ids) + len(reply.calls) > MAX_TOOL_CALLS:
            raise ToolError("Tool execution limit reached")
        ids = {call.id for call in reply.calls}
        if not ids or "" in ids or len(ids) != len(reply.calls) or ids & seen_ids:
            raise ToolError("Invalid tool call IDs")
        seen_ids.update(ids)
        if streaming:
            for call in reply.calls:
                validate_call(call.name, call.arguments, allowed, context)
        history.append(reply)
        for call in reply.calls:
            signature = (call.name, call.arguments)
            if signature in failed_calls:
                raise ToolError("Repeated rejected tool arguments")
            if call.name not in allowed or call.name not in TOOLS:
                raise ToolError("Tool not allowed")
            yield ToolProgress("tool_start", call.name)
            try:
                with timing("tool", tool=call.name):
                    output = await dispatch(call.name, call.arguments, allowed, context)
            except (ToolError, TimeoutError):
                yield ToolProgress("tool_end", call.name, False)
                raise
            yield ToolProgress("tool_end", call.name, "error" not in output)
            if "error" in output:
                failed_calls.add(signature)
            if context is not None:
                if "error" in output:
                    yield Completion(f"The restaurant could not complete that request. {output['error']}", total)
                    return
                if call.name in {"prepare_reservation", "get_reservation"}:
                    status = {"pending": "pending; explicit confirmation is required",
                              "confirmed": "active", "cancelled": "cancelled"}[output["status"]]
                    yield Completion(f"Reservation {output['id']} is {status}.", total)
                    return
                if call.name == "check_availability":
                    state = "available" if output["available"] else "unavailable"
                    start = datetime.fromisoformat(output["starts_at"]).astimezone(LOCAL_ZONE)
                    facts.append(f"A table for {output['party_size']} is {state} on "
                                 f"{start:%A, %d %B %Y at %H:%M} Asia/Kolkata.")
                elif call.name == "get_restaurant_hours":
                    for day, hours in output["hours"].items():
                        facts.append(f"Fictional demo: closed on {day.title()}." if hours == "Closed"
                                     else f"{day.title()}: {hours} Asia/Kolkata.")
                    if output.get("scheduled_starts"):
                        facts.append("Scheduled starts: " + ", ".join(output["scheduled_starts"]) + ".")
                elif call.name == "get_restaurant_details":
                    facts.append(f"{output['restaurant']}: {output['address']}. {output['cuisine']}. "
                                 + ", ".join(output["features"]) + ".")
            history.append(ToolResult(call.id, output))

    raise ToolError("Tool execution limit reached")
