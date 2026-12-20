from app.core.timing import timing
from app.llm.provider import ChatMessage, Completion, LLMProvider, TokenUsage, ToolResult, TurnMessage
from app.tools.dispatcher import ToolError, dispatch
from app.tools.registry import TOOLS
from app.tools.reservations import ToolContext

MAX_ITERATIONS = 5
MAX_TOOL_CALLS = 6


async def run_agent(
    provider: LLMProvider, messages: list[ChatMessage], allowed: frozenset[str],
    context: ToolContext | None = None,
) -> Completion:
    """Keep intermediate requests and results private to this single turn."""
    history: list[TurnMessage] = list(messages)
    definitions = [TOOLS[name].definition() for name in sorted(allowed)]
    failed_calls: set[tuple[str, str]] = set()
    seen_ids: set[str] = set()
    total: TokenUsage | None = TokenUsage(0, 0, 0)
    for iteration in range(MAX_ITERATIONS):
        with timing("llm", iteration=iteration + 1):
            reply = await provider.generate_with_tools(history, definitions)
        if total is not None and reply.usage is not None:
            total = TokenUsage(
                total.prompt_tokens + reply.usage.prompt_tokens,
                total.completion_tokens + reply.usage.completion_tokens,
                total.total_tokens + reply.usage.total_tokens,
            )
        else:
            total = None  # Do not report a partial count as the full cost.
        if isinstance(reply, Completion):
            return Completion(reply.content, total)

        if iteration == MAX_ITERATIONS - 1 or len(seen_ids) + len(reply.calls) > MAX_TOOL_CALLS:
            raise ToolError("Tool execution limit reached")
        ids = {call.id for call in reply.calls}
        if not ids or "" in ids or len(ids) != len(reply.calls) or ids & seen_ids:
            raise ToolError("Invalid tool call IDs")
        seen_ids.update(ids)
        history.append(reply)
        for call in reply.calls:
            signature = (call.name, call.arguments)
            if signature in failed_calls:
                raise ToolError("Repeated rejected tool arguments")
            with timing("tool", tool=call.name if call.name in allowed else "unknown"):
                output = await dispatch(call.name, call.arguments, allowed, context)
            if "error" in output:
                failed_calls.add(signature)
            history.append(ToolResult(call.id, output))

    raise ToolError("Tool execution limit reached")
