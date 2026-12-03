"""Execute model proposals within local authorization and resource limits."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from .config import Settings
from .providers import ModelProvider, ProviderError
from .schemas import Message, Paper, ResearchRequest, ToolCall, ToolResult
from .tools import SEARCH_NAME, SearchArguments, parse_search_arguments, search_fixture_papers

StopReason = Literal["complete", "model_limit", "tool_limit", "deadline", "provider_error"]
SearchTool = Callable[[SearchArguments], Awaitable[tuple[Paper, ...]]]


@dataclass(frozen=True, slots=True)
class RunResult:
    status: StopReason
    answer: str | None
    model_calls: int
    tool_calls: int
    trace: tuple[str, ...]


async def _execute(
    call: ToolCall, request: ResearchRequest, search: SearchTool,
) -> ToolResult:
    if call.name != SEARCH_NAME:
        return ToolResult(call.call_id, error="unknown_tool")
    try:
        args = parse_search_arguments(call.arguments, request)
    except (ValueError, TypeError, RecursionError):
        return ToolResult(call.call_id, error="invalid_arguments")
    try:
        return ToolResult(call.call_id, await search(args))
    except Exception:
        return ToolResult(call.call_id, error="tool_failure")


async def run_agent(
    request: ResearchRequest,
    provider: ModelProvider,
    settings: Settings,
    *,
    search: SearchTool = search_fixture_papers,
) -> RunResult:
    messages: list[Message] = [request]
    trace: list[str] = []
    model_calls = tool_calls = 0
    seen_ids: set[str] = set()
    loop = asyncio.get_running_loop()
    expires_at = loop.time() + settings.run_timeout_seconds
    deadline = asyncio.timeout_at(expires_at)

    def finish(status: StopReason, answer: str | None = None) -> RunResult:
        return RunResult(status, answer, model_calls, tool_calls, (*trace, f"stop: {status}"))

    try:
        async with deadline:
            while model_calls < settings.max_model_calls:
                model_calls += 1
                trace.append(f"model {model_calls}: requested")
                reply = await provider.complete(tuple(messages))
                if loop.time() >= expires_at:
                    return finish("deadline")
                if not reply.calls:
                    if not reply.answer or not reply.answer.strip():
                        return finish("provider_error")
                    return finish("complete", reply.answer)
                ids = {call.call_id for call in reply.calls}
                if "" in ids or len(ids) != len(reply.calls) or seen_ids.intersection(ids):
                    return finish("provider_error")
                seen_ids.update(ids)
                messages.append(reply)
                for position, call in enumerate(reply.calls, start=1):
                    if loop.time() >= expires_at:
                        return finish("deadline")
                    if tool_calls >= settings.max_tool_calls:
                        trace.append(f"model {model_calls} call {position}: tool_limit")
                        return finish("tool_limit")
                    tool_calls += 1
                    tool = SEARCH_NAME if call.name == SEARCH_NAME else "unrecognized_tool"
                    trace.append(f"tool {tool_calls}: {tool} requested")
                    observation = await _execute(call, request, search)
                    if loop.time() >= expires_at:
                        return finish("deadline")
                    messages.append(observation)
                    detail = observation.error or f"ok ({len(observation.papers)} fixtures)"
                    trace.append(f"tool {tool_calls}: {detail}")
            return finish("model_limit")
    except TimeoutError:
        return finish("deadline" if deadline.expired() else "provider_error")
    except ProviderError:
        return finish("provider_error")
