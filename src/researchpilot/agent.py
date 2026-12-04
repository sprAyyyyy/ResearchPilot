"""Execute model proposals within local authorization and resource limits."""

import asyncio
from dataclasses import dataclass, field
from typing import Literal

from .academic import AcademicProvider
from .config import Settings
from .providers import ModelProvider, ProviderError
from .schemas import Message, ResearchRequest, ToolCall
from .tools import SEARCH_NAME, SearchTool, ToolRegistry, search_fixture_papers

StopReason = Literal["complete", "model_limit", "tool_limit", "deadline", "provider_error"]


@dataclass(slots=True)
class RunBudget:
    """One attempt ledger and monotonic deadline per investigation."""

    settings: Settings
    expires_at: float
    model_calls: int = 0
    tool_calls: int = 0
    search_rounds: int = 0
    seen_ids: set[str] = field(default_factory=set)
    candidate_ids: set[str] = field(default_factory=set)
    selected_ids: set[str] = field(default_factory=set)

    @classmethod
    def start(cls, settings: Settings) -> "RunBudget":
        return cls(settings, asyncio.get_running_loop().time() + settings.run_timeout_seconds)

    def take_model(self) -> bool:
        if self.model_calls >= self.settings.max_model_calls:
            return False
        self.model_calls += 1
        return True

    def take_tool(self) -> bool:
        if self.tool_calls >= self.settings.max_tool_calls:
            return False
        self.tool_calls += 1
        return True

    def accept_calls(self, calls: tuple[ToolCall, ...]) -> bool:
        ids = {call.call_id for call in calls}
        if "" in ids or len(ids) != len(calls) or self.seen_ids.intersection(ids):
            return False
        self.seen_ids.update(ids)
        return True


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
    budget = RunBudget.start(settings)
    loop = asyncio.get_running_loop()
    expires_at = budget.expires_at
    deadline = asyncio.timeout_at(expires_at)

    def finish(status: StopReason, answer: str | None = None) -> RunResult:
        return RunResult(status, answer, budget.model_calls, budget.tool_calls, (*trace, f"stop: {status}"))

    try:
        async with deadline:
            while budget.take_model():
                trace.append(f"model {budget.model_calls}: requested")
                reply = await provider.complete(tuple(messages))
                if loop.time() >= expires_at:
                    return finish("deadline")
                if not reply.calls:
                    if not reply.answer or not reply.answer.strip():
                        return finish("provider_error")
                    return finish("complete", reply.answer)
                if not budget.accept_calls(reply.calls):
                    return finish("provider_error")
                messages.append(reply)
                for position, call in enumerate(reply.calls, start=1):
                    if loop.time() >= expires_at:
                        return finish("deadline")
                    if not budget.take_tool():
                        trace.append(f"model {budget.model_calls} call {position}: tool_limit")
                        return finish("tool_limit")
                    tool = call.name if call.name in registry else "unrecognized_tool"
                    trace.append(f"tool {budget.tool_calls}: {tool} requested")
                    observation = await registry.execute(call, request)
                    if loop.time() >= expires_at:
                        return finish("deadline")
                    messages.append(observation)
                    kind = "fixtures" if tool == SEARCH_NAME else "papers"
                    detail = observation.error or f"ok ({len(observation.papers)} {kind})"
                    if observation.retrieval is not None:
                        detail = f"ok ({len(observation.retrieval.evidence)} evidence spans)"
                    trace.append(f"tool {budget.tool_calls}: {detail}")
            return finish("model_limit")
    except TimeoutError:
        return finish("deadline" if deadline.expired() else "provider_error")
    except ProviderError:
        return finish("provider_error")
