"""Execute model proposals within local authorization and resource limits."""

import asyncio
from dataclasses import dataclass
from typing import Literal

from .academic import AcademicProvider
from .config import Settings
from .providers import ModelProvider, ProviderError
from .schemas import Message, ResearchRequest
from .tools import SEARCH_NAME, SearchTool, ToolRegistry, search_fixture_papers

StopReason = Literal["complete", "model_limit", "tool_limit", "deadline", "provider_error"]


@dataclass(frozen=True, slots=True)
class RunResult:
    status: StopReason
    answer: str | None
    model_calls: int
    tool_calls: int
    trace: tuple[str, ...]


async def run_agent(
    request: ResearchRequest,
    provider: ModelProvider,
    settings: Settings,
    *,
    search: SearchTool = search_fixture_papers,
    academic: AcademicProvider | None = None,
) -> RunResult:
    registry = getattr(provider, "tool_registry", None)
    if registry is None:
        registry = ToolRegistry(search, academic)
    elif search is not search_fixture_papers or academic is not None:
        raise ValueError("Configure tools on the model provider's registry")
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
                    tool = call.name if call.name in registry else "unrecognized_tool"
                    trace.append(f"tool {tool_calls}: {tool} requested")
                    observation = await registry.execute(call, request)
                    if loop.time() >= expires_at:
                        return finish("deadline")
                    messages.append(observation)
                    kind = "fixtures" if tool == SEARCH_NAME else "papers"
                    detail = observation.error or f"ok ({len(observation.papers)} {kind})"
                    if observation.retrieval is not None:
                        detail = f"ok ({len(observation.retrieval.evidence)} evidence spans)"
                    trace.append(f"tool {tool_calls}: {detail}")
            return finish("model_limit")
    except TimeoutError:
        return finish("deadline" if deadline.expired() else "provider_error")
    except ProviderError:
        return finish("provider_error")
