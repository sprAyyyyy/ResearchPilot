"""Owner of the research run and its local result lifetime."""

import asyncio
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import asdict, dataclass, replace
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

import httpx

from ..academic_evidence import AcademicMixedEvidence
from ..academic_http import academic_http_client
from ..config import Settings, load_settings
from ..embeddings import FakeEmbedding, MiniLMEmbedding
from ..local_work import local_work, local_work_scope
from ..mcp_integration.client import MCPAcademicProvider, MCPClientError, ProtocolEvent
from ..mcp_integration.contracts import registry_for
from ..model_research import (
    EVIDENCE_FIRST_INVESTIGATOR, EVIDENCE_FIRST_PROMPT_VERSION, INVESTIGATOR, PROMPT_VERSION,
    EvidenceFirstModel, ModelAssessor, ModelPlanner,
)
from ..providers import OpenAIProvider
from ..research_demo import ScriptedAssessor, ScriptedInvestigator, ScriptedPlanner
from ..research_graph import Dependencies, PhasePolicy, ResearchRun, TraceEvent, run_research
from ..research_report import ResearchReport, Usage
from ..retrieval import ChromaEvidenceStore
from ..schemas import ACADEMIC_FATAL_CODES, FatalAcademicError, ResearchRequest
from .academic import AcademicAccess, AcademicUnavailable
from .epoch import EpochAccess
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
        academic: AcademicAccess | None = None, academic_provider_factory=None,
        embedding_factory=MiniLMEmbedding, model_transport: httpx.MockTransport | None = None,
        evidence_first: bool = True, phase_policy: PhasePolicy = PhasePolicy(),
        academic_mixed: AcademicMixedEvidence | None = None,
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("Admission limit must be positive")
        self.results = results if results is not None else ResultRepository()
        self._slots = asyncio.Semaphore(max_concurrent)
        self._settings = settings if settings is not None else load_settings({})
        self._provider_factory = provider_factory
        self._store_factory = store_factory
        self._runner = runner
        self._academic = academic
        self._academic_provider_factory = academic_provider_factory or (lambda: MCPAcademicProvider("academic"))
        self._embedding_factory = embedding_factory
        self._model_transport = model_transport
        self._evidence_first = evidence_first
        self._phase_policy = phase_policy
        self._academic_mixed = academic_mixed

    @property
    def academic_enabled(self) -> bool:
        return self._academic is not None and not self._academic.approval.experimental

    async def research(self, request: ResearchRequest, mode: Mode, *, operator_run: bool = False) -> StoredRun:
        if mode not in ("normal", "research", "partial", "academic"):
            raise ValueError("Unknown research mode")
        academic = self._academic if mode == "academic" else None
        if mode == "academic" and academic is None:
            raise AcademicUnavailable("academic_disabled")
        if academic is not None and academic.approval.experimental and not operator_run:
            raise AcademicUnavailable("academic_experimental_operator_required")
        mixed = self._academic_mixed if mode == "academic" else None
        mixed_approved = isinstance(academic, EpochAccess) and academic.execution.mixed_evidence_approved is True
        if mixed_approved != (mixed is not None) or (mixed is not None and (
            mixed.authorized is not True or not operator_run
            or mixed.binding_sha256 != academic.execution.mixed_binding_sha256
        )):
            raise AcademicUnavailable("academic_mixed_evidence_approval_required")
        if mixed is not None and (
            mixed.trusted_offline_fixtures is not True or not isinstance(self._model_transport, httpx.MockTransport)
            or academic.settings.allow_cloud_private_input
        ):
            raise AcademicUnavailable("academic_pdf_parser_isolation_unverified")
        if self._slots.locked():
            raise CapacityReached
        # The uncontended acquisition has no suspension point on this event loop.
        async with self._slots:
            started = monotonic()
            run_id = uuid4().hex
            corpus = "academic" if academic else "synthetic"
            provider = self._academic_provider_factory() if academic else self._provider_factory()
            if mixed is not None and (
                type(provider) is not MCPAcademicProvider
                or not provider.uses_offline_fixture(academic.accounting_path, academic.journal)
            ):
                raise AcademicUnavailable("academic_pdf_parser_isolation_unverified")
            if provider.mode != corpus:
                raise ValueError("Provider source must match the execution mode")
            settings = self._settings
            meter = None
            model = None
            try:
                with TemporaryDirectory(prefix="researchpilot-app-") as directory:
                    store = None
                    try:
                        async with local_work_scope():
                            if academic:
                                meter = academic.reserve(request.question, run_id=run_id, operator_run=operator_run)
                                if meter.experiment is not None and (
                                    not self._evidence_first or self._phase_policy != PhasePolicy()
                                    or request != ResearchRequest(request.question)
                                ):
                                    raise AcademicUnavailable("academic_experiment_workflow_invalid")
                                if environ.get("OPENALEX_API_KEY", "").strip() != academic.settings.openalex_api_key:
                                    raise AcademicUnavailable("academic_credentials_required")
                                try:
                                    embedding = await local_work(self._embedding_factory, academic.cache_dir)
                                except Exception:
                                    raise AcademicUnavailable("academic_model_cache_unavailable") from None
                                settings = replace(
                                    academic.settings,
                                    max_model_calls=min(academic.settings.max_model_calls, meter.grant.attempts_per_run),
                                )
                            else:
                                embedding = FakeEmbedding()
                            store = (
                                self._store_factory(Path(directory), embedding, corpus, full_text=True)
                                if mixed is not None else self._store_factory(Path(directory), embedding, corpus)
                            )
                            try:
                                transport = (
                                    academic_http_client(self._model_transport)
                                    if meter else nullcontext()
                                )
                                async with transport as client, provider.connect():
                                    registry = registry_for(provider, corpus, evidence=store)
                                    if meter:
                                        model = OpenAIProvider(
                                            client, meter.grant.model, settings.openai_api_key,
                                            tool_registry=registry, system_instructions=(
                                                EVIDENCE_FIRST_INVESTIGATOR if self._evidence_first else INVESTIGATOR
                                            ),
                                            max_output_tokens=meter.grant.output_tokens,
                                            max_input_bytes=meter.grant.input_bytes,
                                            before_request=meter.before_request, observe_usage=meter.observe_usage,
                                            service_tier=meter.price.service_tier, on_configuration_error=meter.reject_configuration,
                                            on_outcome=meter.finish_attempt,
                                            observe_identity=meter.observe_identity if meter.experiment else None,
                                        )
                                        dependencies = Dependencies(
                                            model, ModelPlanner(model), ModelAssessor(model), registry, store,
                                            strict_model_output=meter.grant.experimental,
                                            evidence_roles=EvidenceFirstModel(model) if self._evidence_first else None,
                                            phase_policy=self._phase_policy,
                                            scientific_discovery=mixed is not None,
                                            preserve_provider_rank=mixed is not None,
                                        )
                                    else:
                                        dependencies = Dependencies(
                                            ScriptedInvestigator(registry, mode), ScriptedPlanner(),
                                            ScriptedAssessor(), registry, store,
                                        )
                                    run = (
                                        await self._runner(request, dependencies, settings, _academic_mixed=mixed)
                                        if mixed is not None else await self._runner(request, dependencies, settings)
                                    )
                            except FatalAcademicError as exc:
                                run = self._provider_failure(request, academic=True, reason=exc.code)
                            except MCPClientError:
                                run = self._provider_failure(request, academic=bool(academic))
                            if meter:
                                if run.report.assessment_source != "model" or meter.attempts > run.report.usage.model_calls:
                                    raise ValueError("Unexpected academic run provenance")
                                notices = (
                                    "Model assessment is a proxy for independent scientific review.",
                                    ("Local page excerpts have limited scope." if mixed is not None
                                     else "Abstract evidence does not establish full-paper review."),
                                    "Remote source freshness depends on explicit lookup and refresh.",
                                )
                            else:
                                if run.report.assessment_source != "scripted":
                                    raise ValueError("Unexpected fixture assessment source")
                                notices = (DEMO_NOTICE, ASSESSMENT_NOTICE, SNAPSHOT_NOTICE)
                            report = replace(run.report, limitations=(*notices, *run.report.limitations))
                            await local_work(verify_report, report, request, store)
                            run = replace(run, report=report)
                    finally:
                        if store is not None:
                            store.close()
                elapsed_ms = round((monotonic() - started) * 1000, 2)
                verify_run_metrics(run, request, settings, elapsed_ms)
                execution = {
                    "mode": mode,
                    "embedding": asdict(embedding.identity),
                    "graph_elapsed_ms": run.elapsed_ms,
                    "service_elapsed_ms": elapsed_ms,
                }
                if meter and meter.audit_failed:
                    run = replace(run, report=replace(run.report, limitations=(
                        *run.report.limitations, "Model request audit is incomplete. Reconciliation is required.",
                    )))
                if meter:
                    execution["academic_http_accounting"] = (
                        getattr(provider, "academic_http_accounting", None) or {"status": "unavailable"}
                    )
                    execution.update(meter.summary(), prompt_version=(
                        EVIDENCE_FIRST_PROMPT_VERSION if self._evidence_first else PROMPT_VERSION
                    ),
                                     reported_model=model.reported_model if model else None)
                else:
                    execution.update(provider="scripted", model=None, provider_attempts=0, prompt_version="day06-scripted")
                run = replace(run, report=replace(run.report, execution=execution))
                result = StoredRun(run_id, mode, run, provider.trace, elapsed_ms)
                if meter:
                    if run.report.termination in ACADEMIC_FATAL_CODES or (
                        meter.grant.experimental and run.report.termination in {
                            "provider_error", "invalid_plan", "invalid_assessment", "duplicate_call_id",
                            "deadline", "recursion_limit",
                        }
                    ):
                        meter.reject_configuration()
                    reason = "audit_failure" if meter.audit_failed else run.report.termination
                    academic.finish_run(run_id, run.report.status, reason, locked=meter.bound_exceeded or meter.audit_failed)
                    meter = None
                self.results.add(result)
                return result
            except BaseException as exc:
                if meter:
                    cancelled = isinstance(exc, asyncio.CancelledError)
                    try:
                        academic.finish_run(
                            run_id, "cancelled" if cancelled else "failed",
                            "cancelled" if cancelled else "service_failure",
                            locked=meter.grant.experimental or meter.bound_exceeded or meter.audit_failed,
                        )
                    except AcademicUnavailable:
                        if not cancelled:
                            raise
                raise

    @staticmethod
    def _provider_failure(request: ResearchRequest, *, academic: bool = False, reason="provider_error") -> ResearchRun:
        usage = Usage(0, 0, 0)
        report = ResearchReport(
            question=request.question, status="failed", plan=(), findings=(),
            assessment_source="model" if academic else "scripted",
            evidence=(), references=(), missing_subquestions=(), limitations=("The paper MCP server failed.",),
            search_history=(), usage=usage, termination=reason,
        )
        return ResearchRun(report, (TraceEvent("mcp_startup", reason, usage, 0),), 0, 0, 0)
