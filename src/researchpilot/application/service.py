"""Owner of the offline research run and its local result lifetime."""

import asyncio
from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from ..config import Settings, load_settings
from ..embeddings import FakeEmbedding
from ..local_work import local_work, local_work_scope
from ..mcp_integration.client import MCPAcademicProvider, MCPClientError, ProtocolEvent
from ..mcp_integration.contracts import registry_for
from ..research_demo import ScriptedAssessor, ScriptedInvestigator, ScriptedPlanner
from ..research_graph import Dependencies, ResearchRun, TraceEvent, run_research
from ..research_report import ResearchReport, Usage
from ..retrieval import ChromaEvidenceStore
from ..schemas import ResearchRequest
from .fixture import ASSESSMENT_NOTICE, DEMO_NOTICE, SNAPSHOT_NOTICE, Mode
from .ledger import verify_report, verify_run_metrics


class CapacityReached(Exception):
    """The local application has no free research slot."""


@dataclass(frozen=True, slots=True)
class StoredRun:
    run_id: str
    mode: Mode
    run: ResearchRun
    protocol_trace: tuple[ProtocolEvent, ...]
    service_elapsed_ms: float

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "mode": self.mode,
            "report": self.run.report.to_dict(),
            "trace": [asdict(event) for event in self.run.trace],
            "protocol_trace": [asdict(event) for event in self.protocol_trace],
            "usage": asdict(self.run.report.usage),
            "candidate_count": self.run.candidate_count,
            "selected_count": self.run.selected_count,
            "graph_elapsed_ms": self.run.elapsed_ms,
            "service_elapsed_ms": self.service_elapsed_ms,
        }


class ResultRepository:
    def __init__(self, capacity: int = 16) -> None:
        if capacity < 1:
            raise ValueError("Result capacity must be positive")
        self._capacity = capacity
        self._runs: OrderedDict[str, StoredRun] = OrderedDict()

    def add(self, result: StoredRun) -> None:
        self._runs[result.run_id] = result
        if len(self._runs) > self._capacity:
            self._runs.popitem(last=False)

    def get(self, run_id: str) -> StoredRun | None:
        return self._runs.get(run_id)


class ResearchService:
    def __init__(
        self, *, results: ResultRepository | None = None, max_concurrent: int = 1,
        settings: Settings | None = None, provider_factory=MCPAcademicProvider,
        store_factory=ChromaEvidenceStore, runner=run_research,
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("Admission limit must be positive")
        self.results = results if results is not None else ResultRepository()
        self._slots = asyncio.Semaphore(max_concurrent)
        self._settings = settings if settings is not None else load_settings({})
        self._provider_factory = provider_factory
        self._store_factory = store_factory
        self._runner = runner

    async def research(self, request: ResearchRequest, mode: Mode) -> StoredRun:
        if mode not in ("normal", "research", "partial"):
            raise ValueError("Unknown fixture mode")
        if self._slots.locked():
            raise CapacityReached
        # The uncontended acquisition has no suspension point on this event loop.
        async with self._slots:
            started = monotonic()
            run_id = uuid4().hex
            provider = self._provider_factory()
            if provider.mode != "synthetic":
                raise ValueError("Only the synthetic provider is allowed")
            with TemporaryDirectory(prefix="researchpilot-app-") as directory:
                store = self._store_factory(Path(directory), FakeEmbedding(), "synthetic")
                try:
                    async with local_work_scope():
                        try:
                            async with provider.connect():
                                registry = registry_for(provider, provider.mode, evidence=store)
                                dependencies = Dependencies(
                                    ScriptedInvestigator(registry, mode), ScriptedPlanner(),
                                    ScriptedAssessor(), registry, store,
                                )
                                run = await self._runner(request, dependencies, self._settings)
                        except MCPClientError:
                            run = self._provider_failure(request)
                        report = replace(run.report, limitations=(
                            DEMO_NOTICE, ASSESSMENT_NOTICE, SNAPSHOT_NOTICE, *run.report.limitations,
                        ))
                        if report.assessment_source != "scripted":
                            raise ValueError("Unexpected fixture assessment source")
                        await local_work(verify_report, report, request, store)
                        run = replace(run, report=report)
                finally:
                    store.close()
            elapsed_ms = round((monotonic() - started) * 1000, 2)
            verify_run_metrics(run, request, self._settings, elapsed_ms)
            result = StoredRun(run_id, mode, run, provider.trace, elapsed_ms)
            self.results.add(result)
            return result

    @staticmethod
    def _provider_failure(request: ResearchRequest) -> ResearchRun:
        usage = Usage(0, 0, 0)
        report = ResearchReport(
            question=request.question, status="failed", plan=(), findings=(), assessment_source="scripted",
            evidence=(), references=(), missing_subquestions=(), limitations=("Fixture MCP startup failed.",),
            search_history=(), usage=usage, termination="provider_error",
        )
        return ResearchRun(report, (TraceEvent("mcp_startup", "provider_error", usage, 0),), 0, 0, 0)
