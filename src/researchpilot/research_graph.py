"""Bounded LangGraph orchestration for paper tools and local evidence."""

import asyncio
import json
import re
from contextlib import aclosing
from dataclasses import asdict, dataclass, field, replace
from time import monotonic
from typing import Literal, Protocol, TypedDict

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context

from .academic import normalize_doi
from .agent import RunBudget
from .config import Settings
from .discovery_policy import (
    ResearchIntent, SearchPosition, bibliographic_trace, candidate_rank, protected_candidate, ranking_signals,
    research_intent, terms, trace_text,
)
from .documents import ingest_abstract, sha256
from .local_work import local_work
from .model_research import AssessmentRejected
from .academic_evidence import AcademicLocalPDF, AcademicMixedEvidence
from .offline_evidence import MAX_LOCAL_IMPORTS, LocalFixturePDF
from .offline_retrieval import (
    IndexOwnershipConflict, OfflineRetrievalRegistry, RetrievalReuse, evidence_novelty, synthetic_index_ownership,
)
from .pdf_worker import PDFContainmentError
from .openalex import SearchStrategy
from .providers import ModelProvider, ModelResponseError, ModelTransportError, OpenAIProvider
from .research_report import AssessmentSource, Claim, Reference, ResearchReport, Subquestion, Termination, Usage
from .retrieval import MAX_QUERY_LENGTH, ChromaEvidenceStore, Evidence, RetrievalResult, evidence_in_scope
from .schemas import (
    ACADEMIC_FATAL_CODES, ArgumentRecovery, InvestigationContext, Message, Paper, ResearchRequest, RetrievalEligibility,
    SourceIssue, ToolCall, ToolResult,
    validate_text,
)
from .tools import (
    RETRIEVE_NAME, SEARCH_NAME, ArgumentDiagnostic, EvidenceArgumentError, SearchArguments, ToolRegistry,
    parse_canonical_lookup, parse_evidence_arguments, parse_search_arguments,
)

MAX_CANDIDATES = 20
MAX_SELECTED = 8
MAX_RESEARCH_ROUNDS = 2
MAX_ASSESSMENTS = 20
MAX_SYNTHESIS_EVIDENCE = 8


class Planner(Protocol):
    uses_model: bool

    async def plan(self, request: ResearchRequest) -> tuple[str, ...]: ...


class Assessor(Protocol):
    uses_model: bool
    source: AssessmentSource

    async def assess(
        self, plan: tuple[Subquestion, ...], answer: str, evidence: tuple[Evidence, ...],
    ) -> tuple[Claim, ...]: ...


class EvidenceRoles(Protocol):
    async def gaps(self, request, plan, evidence, sources, missing) -> tuple[tuple[str, ...], tuple[str, ...]]: ...

    async def synthesize(self, request, plan, evidence, sources, missing, conflicts) -> str: ...


@dataclass(frozen=True, slots=True)
class PhasePolicy:
    discovery_window: int = 2
    max_investigation_calls: int = 7
    max_gap_calls: int = 2
    retrieval_queries_per_window: int = 2

    def __post_init__(self) -> None:
        if any(type(value) is not int or not minimum <= value <= maximum for value, minimum, maximum in (
            (self.discovery_window, 1, 3), (self.max_investigation_calls, 1, 7),
            (self.max_gap_calls, 0, 2), (self.retrieval_queries_per_window, 1, 2),
        )):
            raise ValueError("Invalid evidence-first phase policy")


@dataclass(frozen=True, slots=True)
class TraceEvent:
    node: str
    status: str
    usage: Usage
    elapsed_ms: float
    tool: str | None = None
    evidence_ids: tuple[str, ...] = ()
    rejected_batch: tuple[int, int] | None = None
    assessed_batch: tuple[int, int] | None = None
    call_ordinal: int | None = None
    eligible_id_count: int | None = None
    argument_diagnostic: ArgumentDiagnostic | None = None
    failure_kind: str | None = None
    phase_detail: dict | None = None


class ResearchState(TypedDict):
    request: ResearchRequest
    plan: tuple[Subquestion, ...]
    messages: tuple[Message, ...]
    proposals: tuple[ToolCall, ...]
    pending: tuple[ToolCall, ...]
    observations: tuple[ToolResult, ...]
    search_history: tuple[SearchArguments, ...]
    candidates: tuple[Paper, ...]
    selected: tuple[str, ...]
    source_issues: tuple[SourceIssue, ...]
    evidence: tuple[Evidence, ...]
    claims: tuple[Claim, ...]
    missing: tuple[str, ...]
    coverage_conflicts: tuple[str, ...]
    synthesis_evidence: tuple[Evidence, ...]
    answer: str
    usage: Usage
    deadline: float
    termination: Termination | None
    errors: tuple[str, ...]
    trace: tuple[TraceEvent, ...]
    report: ResearchReport | None


@dataclass(frozen=True, slots=True)
class ResearchRun:
    report: ResearchReport
    trace: tuple[TraceEvent, ...]
    candidate_count: int
    selected_count: int
    elapsed_ms: float


@dataclass(frozen=True, slots=True)
class Dependencies:
    model: ModelProvider
    planner: Planner
    assessor: Assessor
    registry: ToolRegistry
    store: ChromaEvidenceStore
    strict_model_output: bool = False
    evidence_roles: EvidenceRoles | None = None
    phase_policy: PhasePolicy = PhasePolicy()
    scientific_discovery: bool = False
    discovery_search_strategy: SearchStrategy = "broad"
    preserve_provider_rank: bool = False


@dataclass(slots=True)
class _Context:
    dependencies: Dependencies
    budget: RunBudget
    investigation_calls: int = 0
    window_calls: int = 0
    gap_calls: int = 0
    intent: ResearchIntent | None = None
    retrieval_keys: set[tuple[str, str]] = field(default_factory=set)
    search_positions: dict[str, SearchPosition] = field(default_factory=dict)

    offline_retrieval: Literal["dynamic", "recover_once"] | None = None
    recovery_used: bool = False
    retrieval_reuse: RetrievalReuse | None = None

    local_fixtures: tuple[LocalFixturePDF | AcademicLocalPDF, ...] = ()
    isolated_fixture_worker: bool = False
    local_attempts: set[tuple[str, str]] = field(default_factory=set)

    @property
    def usage(self) -> Usage:
        budget = self.budget
        return Usage(budget.model_calls, budget.tool_calls, budget.search_rounds)


def _record(state, context, node, status, started, *, tool=None, ids=(), rejected_batch=None, assessed_batch=None,
            call_ordinal=None, eligible_id_count=None, argument_diagnostic=None, failure_kind=None,
            phase_detail=None, **updates):
    usage = context.usage
    event = TraceEvent(node, status, usage, round((monotonic() - started) * 1000, 2), tool, ids, rejected_batch, assessed_batch,
                       call_ordinal, eligible_id_count, argument_diagnostic, failure_kind, phase_detail)
    return {"usage": usage, "trace": (*state["trace"], event), **updates}


def _stop(state, context, node, reason: Termination, started, *, failure_kind=None):
    return _record(state, context, node, reason, started, failure_kind=failure_kind,
                   termination=reason, errors=(*state["errors"], reason))


def _model_failure_kind(exc: Exception) -> str:
    if isinstance(exc, ModelTransportError):
        return "provider_transport"
    if isinstance(exc, ModelResponseError) or isinstance(exc, (ValueError, TypeError)):
        return "model_response"
    return "provider_or_workflow_error"


def _eligibility(state, updates) -> RetrievalEligibility:
    candidates = tuple(paper.paper_id for paper in updates.get("candidates", state["candidates"]))
    quarantine = tuple(issue.paper_id for issue in updates.get("source_issues", state["source_issues"]))
    eligible = tuple(key for key in updates.get("selected", state["selected"]) if key not in quarantine)
    return RetrievalEligibility(
        min(state["request"].max_papers, MAX_SELECTED), candidates, eligible,
        tuple(key for key in candidates if key not in eligible and key not in quarantine), quarantine,
    )


async def planner(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    started = monotonic()
    adapter = context.dependencies.planner
    if adapter.uses_model and not context.budget.take_model():
        return _stop(state, context, "planner", "model_limit", started)
    try:
        objectives = await adapter.plan(state["request"])
    except Exception as exc:
        return _stop(state, context, "planner", "provider_error", started, failure_kind=_model_failure_kind(exc))
    try:
        if not isinstance(objectives, tuple) or not 2 <= len(objectives) <= 4:
            raise ValueError("Expected two to four objectives")
        for text in objectives:
            validate_text(text, "Objective", 400)
            text.encode()
        if len({text.strip().casefold() for text in objectives}) != len(objectives):
            raise ValueError("Duplicate objectives")
    except ValueError:
        return _stop(state, context, "planner", "invalid_plan", started)
    detail = None
    if context.dependencies.scientific_discovery:
        context.intent = research_intent(state["request"].question, objectives)
        objectives = context.intent.core
        detail = {"intent": context.intent.kind, "required": objectives, "auxiliary": context.intent.auxiliary}
    plan = tuple(Subquestion(f"q{index}", text.strip()) for index, text in enumerate(objectives, 1))
    missing = tuple(item.id for item in plan)
    prompt = InvestigationContext(tuple((item.id, item.objective) for item in plan), missing, _eligibility(state, {}))
    return _record(
        state, context, "planner", "planned", started,
        plan=plan, missing=missing, messages=(state["request"], prompt), phase_detail=detail,
    )


async def investigator(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    started = monotonic()
    if not context.budget.take_model():
        return _stop(state, context, "investigator", "model_limit", started)
    try:
        model = context.dependencies.model
        if context.offline_retrieval is not None and isinstance(model, OpenAIProvider):
            reply = await model.complete_with_retrieval_eligibility(state["messages"], _eligibility(state, {}))
        else:
            reply = await model.complete(state["messages"])
        if reply.calls:
            if (context.dependencies.strict_model_output or context.dependencies.evidence_roles is not None) and len(reply.calls) != 1:
                return _stop(state, context, "investigator", "provider_error", started)
            # Bound retained proposals even if an adapter returns an arbitrarily large batch.
            remaining = context.budget.settings.max_tool_calls - context.budget.tool_calls
            if remaining <= 0:
                return _stop(state, context, "investigator", "tool_limit", started)
            calls = reply.calls[:remaining + 1]
            if not context.budget.accept_calls(calls):
                for _ in calls[:remaining]:
                    context.budget.take_tool()
                return _stop(state, context, "investigator", "duplicate_call_id", started)
            return _record(
                state, context, "investigator", "proposed", started,
                pending=calls, proposals=(*state["proposals"], *calls),
                messages=(*state["messages"], replace(reply, calls=calls)),
            )
        if isinstance(state["messages"][-1], ToolResult) and state["messages"][-1].argument_recovery is not None:
            return _stop(state, context, "investigator", "provider_error", started, failure_kind="correction_declined")
        validate_text(reply.answer, "Investigator draft", 12_000)
        reply.answer.encode()
    except Exception as exc:
        return _stop(state, context, "investigator", "provider_error", started, failure_kind=_model_failure_kind(exc))
    return _record(state, context, "investigator", "draft", started, answer=reply.answer)


def _in_scope(request: ResearchRequest, record: Paper | Evidence) -> bool:
    return evidence_in_scope(record.year, record.is_retracted, request.year_from, request.year_to)


def _stage_papers(
    state: ResearchState, store: ChromaEvidenceStore, papers: tuple[Paper, ...],
    search: SearchArguments | None, budget: RunBudget, *, defer_selection: bool = False, preserve_current: bool = False,
    discovery_detail: dict | None = None,
):
    candidates = {paper.paper_id: paper for paper in state["candidates"]}
    selected = dict.fromkeys(state["selected"])
    issues = {issue.paper_id: issue for issue in state["source_issues"]}
    observed = {}
    index_failed = False
    sources = {item.evidence_id: item for item in state["evidence"]}
    request = state["request"]
    for paper in papers:
        if monotonic() >= budget.expires_at or (search is not None and len(observed) >= search.limit):
            break
        observation = None
        if discovery_detail is not None:
            discovery_detail["evaluated_count"] += 1
            if len(discovery_detail["observations"]) < MAX_CANDIDATES:
                observation = {"paper_id": paper.paper_id, "decision": "rejected", "ingestion": "not_attempted"}
                discovery_detail["observations"].append(observation)
        try:
            source = ingest_abstract(paper, store.corpus)
        except (TypeError, ValueError):
            continue
        known = candidates.get(paper.paper_id)
        if not _in_scope(request, paper):
            if known is not None:
                candidates[paper.paper_id] = paper
                status = "retracted" if paper.is_retracted is True else "out_of_scope"
                previous = issues.get(paper.paper_id)
                if previous is None or previous.status != "retracted":
                    issues[paper.paper_id] = SourceIssue(paper.paper_id, status)
                selected.pop(paper.paper_id, None)
                sources = {key: item for key, item in sources.items() if item.paper_id != paper.paper_id}
            continue
        if paper.paper_id in issues:
            # A later search can still be cached. Quarantine lasts for this run.
            continue
        if search is not None and not evidence_in_scope(paper.year, paper.is_retracted, search.year_from, search.year_to):
            continue
        doi = normalize_doi(paper.doi)
        if known is None and (
            (paper.paper_id not in budget.candidate_ids and len(budget.candidate_ids) >= MAX_CANDIDATES) or (
                doi is not None and any(normalize_doi(item.doi) == doi for item in candidates.values())
            )
        ):
            continue
        budget.candidate_ids.add(paper.paper_id)
        candidates[paper.paper_id] = observed[paper.paper_id] = paper
        if discovery_detail is not None:
            discovery_detail["admitted_count"] += 1
        if observation is not None:
            observation["decision"] = "admitted"
        if known == paper and (paper.paper_id in selected or source is None):
            continue
        previous_source = ingest_abstract(known, store.corpus) if preserve_current and known is not None else None
        same_source = source is not None and previous_source is not None and (
            replace(previous_source, retrieved_at=source.retrieved_at) == source
        )
        previous_evidence = tuple(
            item for item in sources.values()
            if item.paper_id == paper.paper_id and (same_source or item.pdf is not None)
        )
        sources = {key: item for key, item in sources.items() if item.paper_id != paper.paper_id}
        if source is None:
            selected.pop(paper.paper_id, None)
        elif paper.paper_id in budget.selected_ids or (
            not defer_selection and len(budget.selected_ids) < min(request.max_papers, MAX_SELECTED)
        ):
            # Reserve before indexing. Failed or cancelled writes cannot free a source slot.
            budget.selected_ids.add(paper.paper_id)
            try:
                indexed = bool(store.ingest(paper))
                if observation is not None:
                    observation["ingestion"] = "indexed" if indexed else "no_indexed_chunks"
                if indexed:
                    selected[paper.paper_id] = None
                    for item in previous_evidence:
                        current = item if item.pdf else replace(item, retrieved_at=source.retrieved_at)
                        if store.validate_evidence(current):
                            sources[current.evidence_id] = current
                else:
                    selected.pop(paper.paper_id, None)
            except Exception:
                selected.pop(paper.paper_id, None)
                index_failed = True
                if observation is not None:
                    observation["ingestion"] = "failed"
    return (
        tuple(candidates.values()), tuple(selected), tuple(sources.values()), tuple(observed.values()),
        tuple(issues.values()), index_failed,
    )


def _current_evidence(state: ResearchState, store: ChromaEvidenceStore, records: tuple[Evidence, ...]):
    papers = {paper.paper_id: paper for paper in state["candidates"]}
    eligible = {}
    quarantined = {issue.paper_id for issue in state["source_issues"]}
    for record in records:
        paper = papers.get(record.paper_id)
        if (
            record.paper_id in quarantined or record.paper_id not in state["selected"]
            or paper is None or not _in_scope(state["request"], record)
        ):
            continue
        if record.access_level == "full_text":
            if (store.full_text_enabled and record.corpus == store.corpus and _in_scope(state["request"], paper)
                    and store.validate_evidence(record)):
                eligible.setdefault(record.evidence_id, record)
            continue
        source = ingest_abstract(paper, store.corpus)
        if (
            source is not None and record.document_id == source.document_id
            and record.source_sha256 == source.content_sha256
            and (record.year, record.is_retracted, record.corpus, record.provider, record.access_level,
                 record.doi, record.source_url, record.retrieved_at, record.license) ==
            (source.year, source.is_retracted, source.corpus, source.provider, source.access_level,
             source.doi, source.source_url, source.retrieved_at, source.license)
            and store.validate_evidence(record)
        ):
            eligible.setdefault(record.evidence_id, record)
    return tuple(eligible.values())


def _remember_search_positions(
    context: _Context, search: SearchArguments, returned: tuple[Paper, ...], admitted: tuple[Paper, ...],
) -> None:
    admitted_ids = {paper.paper_id for paper in admitted}
    query = sha256(" ".join(search.query.casefold().split()))
    for rank, paper in enumerate(returned[:search.limit], 1):
        if paper.paper_id not in admitted_ids:
            continue
        position = SearchPosition(
            context.budget.tool_calls, query, context.dependencies.discovery_search_strategy,
            search.year_from, search.year_to, rank, paper.paper_id,
        )
        previous = context.search_positions.get(paper.paper_id)
        if previous is None or position.order < previous.order:
            context.search_positions[paper.paper_id] = position


async def _execute_retrieval(deps: Dependencies, call: ToolCall, request: ResearchRequest) -> ToolResult:
    if not deps.store.full_text_enabled:
        return await deps.registry.execute(call, request)
    # Manifest v3 uses the same retrieval arguments and budget as the registry.
    try:
        args = parse_evidence_arguments(call.arguments, request, deps.store.corpus)
    except EvidenceArgumentError:
        return ToolResult(call.call_id, error="invalid_arguments")
    try:
        result = await local_work(
            deps.store.retrieve_evidence, args.query, args.paper_ids, args.k,
            year_from=request.year_from, year_to=request.year_to,
        )
    except Exception:
        return ToolResult(call.call_id, error="tool_failure")
    return ToolResult(call.call_id, retrieval=result, source="openalex" if deps.store.corpus == "academic" else "synthetic_fixture")


async def tool_execution(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    deps = context.dependencies
    started = monotonic()
    if not context.budget.take_tool():
        return _stop(state, context, "tool_execution", "tool_limit", started)
    call, *remaining = state["pending"]
    request = state["request"]
    name = call.name if call.name in deps.registry else "unrecognized_tool"
    result = None
    correcting = bool(state["observations"] and state["observations"][-1].argument_recovery)
    returned = ()
    history = state["search_history"]
    search = None
    diagnostic = None
    failure_kind = None
    eligible_count = None
    if name == RETRIEVE_NAME:
        eligibility = _eligibility(state, {})
        eligible_count = len(eligibility.eligible_paper_ids)
        try:
            args = parse_evidence_arguments(
                call.arguments, replace(request, max_papers=eligibility.selection_limit), deps.store.corpus,
            )
            requested = set(args.paper_ids)
            if not requested.issubset(eligibility.eligible_paper_ids):
                if requested.intersection(eligibility.quarantined_paper_ids):
                    code = "quarantined_id"
                elif requested.issubset(eligibility.candidate_paper_ids):
                    code = "unindexed_or_unselected_id"
                else:
                    code = "unselected_id"
                raise EvidenceArgumentError(ArgumentDiagnostic(
                    code, "paper_ids", "IDs from the current eligible set", len(args.paper_ids), True, False,
                ))
        except EvidenceArgumentError as exc:
            diagnostic = exc.diagnostic
            result = ToolResult(call.call_id, error="invalid_arguments")
    if correcting and name != RETRIEVE_NAME:
        result = ToolResult(call.call_id, error="invalid_arguments")
    elif name in (SEARCH_NAME, "search_papers"):
        try:
            search = parse_search_arguments(call.arguments, request)
            history = (*history, search)
        except (ValueError, TypeError, RecursionError):
            result = ToolResult(call.call_id, error="invalid_arguments")
    reuse = context.retrieval_reuse
    identity = None
    reused = False
    captured = False
    proposed = 0
    validated = ()
    if reuse is not None and result is None and name == RETRIEVE_NAME:
        if monotonic() >= context.budget.expires_at:
            return _stop(state, context, "tool_execution", "deadline", started)
        if not correcting:
            identity, result = await local_work(
                reuse.lookup, deps.store, state, args, eligibility.eligible_paper_ids, call.call_id,
                _current_evidence,
            )
        # Give the graph's enclosing timeout and external cancellation a checkpoint after validation.
        await asyncio.sleep(0)
        if monotonic() >= context.budget.expires_at:
            return _stop(state, context, "tool_execution", "deadline", started)
        if result is not None:
            reused = reuse.accept(
                deps.store, state, identity, result, _eligibility(state, {}).eligible_paper_ids, _current_evidence,
            )
            if monotonic() >= context.budget.expires_at:
                return _stop(state, context, "tool_execution", "deadline", started)
            if not reused:
                result = None
                identity = None
    dispatched = result is None
    if dispatched:
        if identity is not None:
            result, captured = await deps.registry.acquire(call, request, reuse, identity)
        else:
            result = (
                await _execute_retrieval(deps, call, request) if name == RETRIEVE_NAME
                else await deps.registry.execute(call, request)
            )
    if context.intent and name in (SEARCH_NAME, "search_papers", "get_paper"):
        returned = tuple(paper.paper_id for paper in result.papers[:20])
    discovery_detail = None
    if reuse is not None and name in (SEARCH_NAME, "search_papers", "get_paper"):
        discovery_detail = {"evaluated_count": 0, "admitted_count": 0, "observations": []}
    normalized_count = len(result.papers)
    updates = {}
    verified = ()
    index_failed = False
    try:
        if result.papers:
            candidates, selected, evidence, observed, issues, index_failed = await local_work(
                _stage_papers, state, deps.store, result.papers, search, context.budget,
                defer_selection=deps.evidence_roles is not None, preserve_current=context.intent is not None,
                discovery_detail=discovery_detail,
            )
            updates = {"candidates": candidates, "selected": selected, "evidence": evidence, "source_issues": issues}
            if (deps.preserve_provider_rank and context.intent is not None
                    and context.intent.kind == "original_publication" and search is not None and not result.error):
                _remember_search_positions(context, search, result.papers, observed)
            result = replace(result, papers=observed)
        if result.retrieval is not None:
            proposed = len(result.retrieval.evidence)
            verified = result.retrieval.evidence if reused else await local_work(
                _current_evidence, state, deps.store, result.retrieval.evidence,
            )
            validated = verified
            if len(verified) != len(result.retrieval.evidence):
                result = ToolResult(call.call_id, error="tool_failure")
                verified = ()
            else:
                result = replace(result, retrieval=RetrievalResult(deps.store.corpus, verified))
                by_id = {item.evidence_id: item for item in (*state["evidence"], *verified)}
                updates["evidence"] = tuple(by_id.values())
    except Exception:
        result = ToolResult(call.call_id, error="tool_failure")
    if captured and result.error is None and verified:
        reuse.remember(deps.store, identity, result)
    issue = None
    if name == "get_paper" and result.error != "invalid_arguments":
        try:
            paper_id = parse_canonical_lookup(call.arguments, deps.store.corpus)
        except (ValueError, TypeError, RecursionError):
            pass
        else:
            if result.source_issue is not None and result.source_issue.paper_id == paper_id:
                issue = result.source_issue
            elif paper_id in context.budget.selected_ids and (
                result.error is not None or paper_id not in updates.get("selected", state["selected"])
            ):
                issue = SourceIssue(paper_id, "freshness_unverified")
    if issue is not None:
        issues = {item.paper_id: item for item in updates.get("source_issues", state["source_issues"])}
        previous = issues.get(issue.paper_id)
        if previous is None or issue.status == "retracted" or previous.status == "freshness_unverified":
            issues[issue.paper_id] = issue
        issue = issues[issue.paper_id]
        result = replace(result, source_issue=issue)
        updates.update(
            source_issues=tuple(issues.values()),
            selected=tuple(key for key in updates.get("selected", state["selected"]) if key != issue.paper_id),
            evidence=tuple(item for item in updates.get("evidence", state["evidence"]) if item.paper_id != issue.paper_id),
        )
    if result.error in {"invalid_arguments", "unknown_tool"}:
        failure_kind = "tool_argument_validation"
        diagnostic = diagnostic or ArgumentDiagnostic(result.error)
    elif index_failed or (name == RETRIEVE_NAME and result.error == "tool_failure"):
        failure_kind = "evidence_backend"
    quarantine_failed = False
    if context.local_fixtures:
        prior = {item.paper_id for item in state["source_issues"] if item.status == "retracted"}
        for item in updates.get("source_issues", ()):
            if item.status == "retracted" and item.paper_id not in prior:
                try:
                    await local_work(deps.store.quarantine_paper, item.paper_id)
                except Exception:
                    quarantine_failed = True
                    failure_kind = "quarantine_storage_failure"
    result = replace(result, retrieval_eligibility=_eligibility(state, updates))
    termination = result.error if result.error in ACADEMIC_FATAL_CODES else None
    if quarantine_failed or ((deps.strict_model_output or deps.evidence_roles is not None)
                             and result.error in {"invalid_arguments", "unknown_tool"}):
        termination = "provider_error"
    recovery = None
    if diagnostic is not None and diagnostic.code == "unindexed_or_unselected_id" and (
        _may_correct_arguments(state, context, result.retrieval_eligibility)
    ):
        context.recovery_used = True
        ids = result.retrieval_eligibility.eligible_paper_ids
        recovery = ArgumentRecovery("unindexed_or_unselected_id", "paper_ids", ids, 1, len(ids))
        result = replace(result, argument_recovery=recovery)
        termination = None
    if correcting and result.error is not None and termination is None:
        termination = "provider_error"
    offline_detail = {}
    if reuse is not None:
        invalidated = set(item.evidence_id for item in state["evidence"]) - {
            item.evidence_id for item in updates.get("evidence", state["evidence"])
        }
        if name == RETRIEVE_NAME:
            try:
                ledger = (_current_evidence(state, deps.store, state["evidence"]) if reused else
                          await local_work(_current_evidence, state, deps.store, state["evidence"]))
            except Exception:
                ledger = None
            offline_detail["retrieval"] = evidence_novelty(proposed, validated, verified, ledger) | {
                "backend_dispatched": dispatched, "reused": reused,
            }
        if discovery_detail is not None:
            evaluated = discovery_detail["evaluated_count"]
            offline_detail["discovery"] = discovery_detail | {
                "raw_provider_count": None, "normalization_losses": None,
                "normalized_count": normalized_count, "input_count": normalized_count,
                "rejected_count": evaluated - discovery_detail["admitted_count"],
                "unexamined_count": normalized_count - evaluated,
            }
        offline_detail["retrieval_overhead"] = reuse.measurements()
        offline_detail["invalidated_evidence_count"] = len(invalidated)
    if reused:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError
        if monotonic() >= context.budget.expires_at:
            return _stop(state, context, "tool_execution", "deadline", started)
    return _record(
        state, context, "tool_execution", issue.status if issue is not None else result.error or (
            "index_ingestion_failed" if index_failed else "ok"
        ), started,
        tool=name, ids=tuple(item.evidence_id for item in verified),
        call_ordinal=context.budget.tool_calls, eligible_id_count=eligible_count,
        argument_diagnostic=diagnostic, failure_kind=failure_kind,
        phase_detail=(
            {"initiator": "model", "accepted": len(verified),
             "rejected": int(failure_kind in {"tool_argument_validation", "evidence_backend"}),
             "eligible_paper_ids": result.retrieval_eligibility.eligible_paper_ids,
             **({"dispatched": dispatched, "recovery_offered": recovery is not None,
                 "recovery_consumed": context.recovery_used,
                 "correction_outcome": ("rejected" if result.error else "accepted") if correcting else None,
                 **_phase_remaining(context),
                 "tool_remaining": context.budget.settings.max_tool_calls - context.budget.tool_calls,
                 } if context.offline_retrieval is not None else {}),
             **offline_detail,
             **({"returned_source_ids": returned, "search": {
                 "strategy": deps.discovery_search_strategy, "query": trace_text(search.query, 250), "year_from": search.year_from,
                 "year_to": search.year_to, "limit": search.limit,
             } if search else None, **_phase_remaining(context),
                 "tool_remaining": max(0, context.budget.settings.max_tool_calls - context.budget.tool_calls),
             } if context.intent else {})}
            if deps.evidence_roles is not None else None
        ),
        termination=termination,
        pending=tuple(remaining), search_history=history,
        observations=(*state["observations"], result), messages=(*state["messages"], result),
        errors=(*state["errors"], result.error) if result.error else state["errors"], **updates,
    )


def _reconcile(plan, claims, ledger):
    subjects = {item.id for item in plan}
    allowed = {item.evidence_id for item in ledger}
    reconciled = {}
    for claim in claims:
        if not isinstance(claim, Claim) or claim.subquestion_id not in subjects or claim.assessment not in (
            "supported", "insufficient", "conflicting",
        ):
            raise ValueError("Invalid assessment")
        validate_text(claim.text, "Claim", 2000)
        claim.text.encode()
        if not isinstance(claim.evidence_ids, tuple) or len(claim.evidence_ids) > 20 or any(
            not isinstance(identifier, str) for identifier in claim.evidence_ids
        ):
            raise ValueError("Invalid evidence association")
        ids = tuple(dict.fromkeys(identifier for identifier in claim.evidence_ids if identifier in allowed))
        status = claim.assessment
        if status == "supported" and (not ids or not set(claim.evidence_ids).issubset(allowed)):
            status = "insufficient"
        key = (claim.subquestion_id, claim.text)
        previous = reconciled.get(key)
        if previous is not None and previous.assessment == "conflicting" and status != "conflicting":
            continue
        reconciled[key] = replace(claim, assessment=status, evidence_ids=ids)
    return tuple(reconciled.values())


def _missing(plan, claims):
    supported = {item.subquestion_id for item in claims if item.assessment == "supported"}
    conflicts = {item.subquestion_id for item in claims if item.assessment == "conflicting"}
    return tuple(item.id for item in plan if item.id not in supported or item.id in conflicts)


async def verifier(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    started = monotonic()
    assessor = context.dependencies.assessor
    budget = context.budget
    try:
        ledger = await local_work(_current_evidence, state, context.dependencies.store, state["evidence"])
        if assessor.uses_model and not budget.take_model():
            return _stop(state, context, "verifier", "model_limit", started)
        claims = await assessor.assess(state["plan"], state["answer"], ledger)
    except AssessmentRejected as exc:
        return _record(
            state, context, "verifier", "invalid_assessment", started,
            termination="invalid_assessment", errors=(*state["errors"], "invalid_assessment"),
            rejected_batch=(exc.claims, exc.citations),
        )
    except Exception as exc:
        return _stop(state, context, "verifier", "provider_error", started, failure_kind=_model_failure_kind(exc))
    try:
        if not isinstance(claims, tuple) or len(claims) > MAX_ASSESSMENTS:
            raise ValueError("Invalid assessment batch")
        findings = _reconcile(state["plan"], (*state["claims"], *claims), ledger)
    except (ValueError, TypeError):
        return _stop(state, context, "verifier", "invalid_assessment", started)
    missing = _missing(state["plan"], findings)
    batch_counts = (len(claims), sum(len(claim.evidence_ids) for claim in claims))
    updates = {"evidence": ledger, "claims": findings, "missing": missing}
    if not missing:
        return _record(state, context, "verifier", "sufficient", started, termination="sufficient", assessed_batch=batch_counts, **updates)
    if budget.model_calls >= budget.settings.max_model_calls:
        reason = "model_limit"
    elif budget.tool_calls >= budget.settings.max_tool_calls:
        reason = "tool_limit"
    elif budget.search_rounds >= min(MAX_RESEARCH_ROUNDS, budget.settings.max_research_retries):
        reason = "search_limit"
    else:
        budget.search_rounds += 1
        prompt = InvestigationContext(
            tuple((item.id, item.objective) for item in state["plan"]), missing, _eligibility(state, {}),
        )
        return _record(
            state, context, "verifier", "research_again", started,
            messages=(*state["messages"], prompt), assessed_batch=batch_counts, **updates,
        )
    return _record(state, context, "verifier", reason, started, termination=reason, assessed_batch=batch_counts, **updates)


def _phase_remaining(context: _Context) -> dict:
    policy = context.dependencies.phase_policy
    remaining = context.budget.settings.max_model_calls - context.budget.model_calls
    return {
        "model_remaining": remaining,
        "final_model_reserve": min(2, remaining),
        "discovery_remaining": min(max(0, remaining - 2), policy.max_investigation_calls - context.investigation_calls),
        "gap_remaining": min(max(0, remaining - 2), policy.max_gap_calls - context.gap_calls),
    }


def _can_discover(context: _Context) -> bool:
    return (
        _phase_remaining(context)["discovery_remaining"] > 0
        and context.budget.tool_calls + 1 < context.budget.settings.max_tool_calls
    )


def _may_correct_arguments(state: ResearchState, context: _Context, eligibility: RetrievalEligibility) -> bool:
    return (
        context.offline_retrieval == "recover_once"
        and not context.recovery_used
        and bool(eligibility.eligible_paper_ids)
        and not eligibility.quarantined_paper_ids
        and not state["errors"]
        and not any(
            event.failure_kind or any(
                candidate.get("decision") == "index_ingestion_failed"
                for candidate in (event.phase_detail or {}).get("candidates", ())
            )
            for event in state["trace"]
        )
        and context.window_calls < context.dependencies.phase_policy.discovery_window
        and monotonic() < context.budget.expires_at
        and _can_discover(context)
    )


async def discovery(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    if not _can_discover(context):
        return _record(state, context, "discovery", "window_closed", monotonic(), phase_detail=_phase_remaining(context))
    context.investigation_calls += 1
    context.window_calls += 1
    updates = await investigator(state, runtime)
    event = replace(updates["trace"][-1], node="discovery", phase_detail=_phase_remaining(context))
    updates.pop("answer", None)
    return updates | {"trace": (*updates["trace"][:-1], event)}


def _tokens(text: str) -> set[str]:
    return {word for word in re.findall(r"[^\W_]+", text.casefold()) if len(word) >= 3}


def _select_candidates(
    state: ResearchState, store: ChromaEvidenceStore, budget: RunBudget, intent: ResearchIntent | None = None,
    can_follow: bool = False, positions: dict[str, SearchPosition] | None = None,
):
    query = _tokens(state["request"].question)
    objectives = tuple(_tokens(item.objective) for item in state["plan"] if item.id in state["missing"])
    eligible = dict.fromkeys(state["selected"])
    quarantine = {item.paper_id for item in state["source_issues"]}
    ranked = []
    decisions = []
    signals = {}
    required = tuple(item.objective for item in state["plan"] if item.id in state["missing"])
    if intent:
        required = required or intent.core
        signals = {p.paper_id: ranking_signals(p, state["request"].question, required, intent)
                   for p in state["candidates"]}
    for paper in state["candidates"]:
        key = paper.paper_id
        if key in quarantine or not _in_scope(state["request"], paper):
            decisions.append({"paper_id": key, "decision": "excluded_scope_or_quarantine"})
            continue
        if key in budget.selected_ids:
            decisions.append({"paper_id": key, "decision": "already_indexed" if key in eligible else "slot_already_consumed"})
            continue
        if ingest_abstract(paper, store.corpus) is None:
            decisions.append({"paper_id": key, "decision": "no_usable_abstract"})
            continue
        title = _tokens(paper.title or "")
        abstract = _tokens(paper.abstract or "")
        # Use title and abstract relevance, with a secondary signal for uncovered objectives.
        score = 3 * len(title & query) + len(abstract & query) + max(
            (len(words & (title | abstract)) for words in objectives), default=0,
        )
        ranked.append((score, paper))
    limit = min(state["request"].max_papers, MAX_SELECTED)
    # Retain one slot for follow-up when the initial window can still index evidence.
    initial = budget.search_rounds == 0 and budget.settings.max_research_retries > 0
    target = limit - 1 if initial and limit > 1 else limit
    if intent and budget.settings.max_research_retries:
        remaining_windows = max(0, min(MAX_RESEARCH_ROUNDS, budget.settings.max_research_retries) - budget.search_rounds)
        target = max(1, limit - remaining_windows) if can_follow else limit
    covered = {i for key in eligible for i, value in enumerate(signals.get(key, {}).get("objective_coverage", ()))
               if value >= 0.5}
    ranked.sort(key=lambda entry: (-entry[0], entry[1].paper_id))
    protected = protected_candidate(
        [paper for _, paper in ranked], positions, state["request"].question,
    ) if positions and intent and intent.kind == "original_publication" and len(budget.selected_ids) < target else None
    while ranked:
        index = next(i for i, (_, paper) in enumerate(ranked) if paper.paper_id == protected) if protected else (
            min(range(len(ranked)), key=lambda i: candidate_rank(
                signals[ranked[i][1].paper_id], intent, ranked[i][1], covered,
            )) if intent else 0
        )
        score, paper = ranked.pop(index)
        protection = paper.paper_id == protected
        protected = None
        key = paper.paper_id
        if len(budget.selected_ids) >= target or monotonic() >= budget.expires_at:
            decision = "selection_or_time_limit"
        else:
            budget.selected_ids.add(key)
            try:
                indexed = bool(store.ingest(paper))
            except Exception:
                decision = "index_ingestion_failed"
            else:
                decision = "indexed" if indexed else "no_indexed_chunks"
                if indexed:
                    eligible[key] = None
                    if intent:
                        covered.update(i for i, value in enumerate(signals[key]["objective_coverage"]) if value >= 0.5)
        details = {} if intent else {"score": score}
        if positions is not None:
            details["provider_rank_protected"] = protection and decision != "selection_or_time_limit"
        decisions.append({"paper_id": key, "decision": decision} | details)
    if intent:
        metadata = {p.paper_id: bibliographic_trace(p) for p in state["candidates"]}
        decisions = [metadata[d["paper_id"]] | d | {"signals": signals[d["paper_id"]]} for d in decisions]
    if positions is not None:
        for item in decisions:
            if (position := positions.get(item["paper_id"])) is not None:
                item["search_position"] = asdict(position)
    return tuple(eligible), decisions


async def candidate_selection(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    started = monotonic()
    selected, decisions = await local_work(
        _select_candidates, state, context.dependencies.store, context.budget, context.intent,
        bool(context.intent) and _can_discover(context),
        context.search_positions if context.dependencies.preserve_provider_rank
        and context.intent and context.intent.kind == "original_publication" else None,
    )
    return _record(state, context, "candidate_selection", "ranked", started, selected=selected, phase_detail={
        "candidates": decisions, "eligible_paper_ids": selected, **_phase_remaining(context),
        **({"index_slots_consumed": len(context.budget.selected_ids),
            "tool_remaining": context.budget.settings.max_tool_calls - context.budget.tool_calls} if context.intent else {}),
    })


def _retrieval_queries(state: ResearchState) -> tuple[str, ...]:
    question = " ".join(state["request"].question.split())
    objectives = [" ".join(item.objective.split()) for item in state["plan"] if item.id in state["missing"]]
    focused = " ".join(objectives)
    return tuple(dict.fromkeys(value[:MAX_QUERY_LENGTH].strip() for value in (question, focused) if value.strip()))


def _select_evidence_context(state: ResearchState, ledger: tuple[Evidence, ...]) -> tuple[Evidence, ...]:
    """Cover objectives and sources using bounded, deterministic lexical signals."""
    question = _tokens(state["request"].question)
    objectives = tuple(_tokens(item.objective) for item in state["plan"])
    priorities = set(state["missing"]) | set(state["coverage_conflicts"])
    weights = tuple(2 if item.id in priorities else 1 for item in state["plan"])
    candidates = {}
    for item in ledger:
        terms = _tokens(item.excerpt)
        fit = tuple(len(terms & words) / max(1, len(words)) for words in objectives)
        candidates[item.evidence_id] = (item, len(terms & question), fit)
    best = [0.0] * len(objectives)
    sources = set()
    selected = []
    while candidates and len(selected) < MAX_SYNTHESIS_EVIDENCE:
        def rank(entry):
            item, question_hits, fit = entry
            gain = sum(weight * max(0, score - covered) for weight, score, covered in zip(weights, fit, best, strict=True))
            relevance = sum(weight * score for weight, score in zip(weights, fit, strict=True))
            # Rank is a weak within-query signal. Raw distances from different queries are not compared.
            return (
                -gain, -(question_hits > 0 or relevance > 0), -(item.paper_id not in sources),
                -question_hits, -relevance, item.rank, item.evidence_id,
            )

        item, _, fit = min(candidates.values(), key=rank)
        del candidates[item.evidence_id]
        selected.append(item)
        sources.add(item.paper_id)
        best = [max(covered, score) for covered, score in zip(best, fit, strict=True)]
    return tuple(selected)


class AcademicEvidenceInvalid(ValueError):
    """Authoritative academic mixed-evidence validation rejected the current ledger."""


async def _current_context(state: ResearchState, store: ChromaEvidenceStore) -> tuple[tuple[Evidence, ...], dict]:
    try:
        ledger = await local_work(_current_evidence, state, store, state["evidence"])
    except Exception:
        if store.full_text_enabled and store.corpus == "academic":
            raise AcademicEvidenceInvalid("academic_mixed_evidence_invalid") from None
        raise
    if store.full_text_enabled and store.corpus == "academic" and len(ledger) != len(state["evidence"]):
        raise AcademicEvidenceInvalid("academic_mixed_evidence_invalid")
    selected = _select_evidence_context(state, ledger)
    return selected, {
        "validated_evidence_count": len(ledger),
        "selected_evidence_ids": tuple(item.evidence_id for item in selected),
        "selected_source_count": len({item.paper_id for item in selected}),
        "priority_objectives": tuple(item.id for item in state["plan"]
                                     if item.id in state["missing"] or item.id in state["coverage_conflicts"]),
    }


async def evidence_acquisition(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    deps = context.dependencies
    started = monotonic()
    ledger = {
        item.evidence_id: item
        for item in await local_work(_current_evidence, state, deps.store, state["evidence"])
    }
    offline_detail = {}
    if context.retrieval_reuse is not None:
        offline_detail["invalidated_evidence_count"] = len({item.evidence_id for item in state["evidence"]} - ledger.keys())
    eligible = _eligibility(state, {}).eligible_paper_ids
    attempts = []
    skips = []
    revision = None
    if context.intent and eligible:
        try:
            revision = await local_work(deps.store.corpus_revision, eligible)
        except Exception:
            return _record(state, context, "evidence_acquisition", "backend_error", started,
                           failure_kind="evidence_backend", errors=(*state["errors"], "corpus_revision_unavailable"))
        objectives = [item.objective for item in state["plan"] if item.id in state["missing"]]
        # Least covered core objectives first. The question is a fallback and a second view.
        objectives.sort(key=lambda text: max((len(terms(text) & terms(e.excerpt)) for e in ledger.values()), default=0))
        queries = (*objectives, state["request"].question)
    else:
        queries = _retrieval_queries(state)[:deps.phase_policy.retrieval_queries_per_window] if eligible else ()
    bounded = dict.fromkeys([await local_work(deps.store.bound_host_query, query) for query in queries])
    for query in bounded:
        if not query:
            continue
        query_id = sha256(" ".join(query.casefold().split()))
        if revision is not None and (query_id, revision) in context.retrieval_keys:
            skips.append({"query_id": query_id, "reason": "unchanged_query_and_corpus"})
            continue
        if len(attempts) >= deps.phase_policy.retrieval_queries_per_window or (
            monotonic() >= context.budget.expires_at or not context.budget.take_tool()
        ):
            break
        if revision is not None:
            context.retrieval_keys.add((query_id, revision))
        # Internal invocation uses registry validation without adding an assistant call or tool message.
        call = ToolCall("host-evidence", RETRIEVE_NAME, json.dumps({"query": query, "paper_ids": eligible, "k": 4}))
        result = await _execute_retrieval(deps, call, state["request"])
        proposals = result.retrieval.evidence if result.retrieval is not None and result.error is None else ()
        error = result.error
        try:
            accepted = await local_work(_current_evidence, state, deps.store, proposals) if proposals else ()
        except Exception:
            accepted = ()
            error = "tool_failure"
        prior_ledger = tuple(ledger.values()) if context.retrieval_reuse is not None else ()
        new_count = sum(item.evidence_id not in ledger for item in accepted)
        if error in ACADEMIC_FATAL_CODES:
            outcome, failure_kind, termination = "fatal_academic", "academic", error
        elif error in {"invalid_arguments", "unknown_tool"}:
            outcome = "argument_error" if error == "invalid_arguments" else "contract_error"
            failure_kind, termination = "tool_argument_validation" if error == "invalid_arguments" else "tool_contract", "provider_error"
        elif error == "tool_failure" or len(accepted) != len(proposals):
            outcome, failure_kind, termination = "backend_error", "evidence_backend", None
        elif error is not None or result.retrieval is None:
            error = "internal_retrieval_contract"
            outcome, failure_kind, termination = "contract_error", "tool_contract", "provider_error"
        else:
            outcome, failure_kind, termination = ("retrieved" if accepted else "empty"), None, None
            ledger.update((item.evidence_id, item) for item in accepted)
        attempts.append({
            "initiator": "host", "tool_ordinal": context.budget.tool_calls,
            "query": trace_text(query, MAX_QUERY_LENGTH) if context.intent else query,
            "retrieved_evidence_ids": tuple(item.evidence_id for item in accepted) if failure_kind is None else (),
            "accepted": len(accepted) if failure_kind is None else 0,
            "rejected": len(proposals) if failure_kind is not None else 0,
            "error": error, "outcome": outcome,
            **({"retrieval": evidence_novelty(
                len(proposals), accepted, accepted if failure_kind is None else (), prior_ledger,
            ) | {"backend_dispatched": True, "reused": False}} if context.retrieval_reuse is not None else {}),
            **({"query_id": query_id, "new_evidence": new_count if failure_kind is None else 0,
                "repeated_evidence": len(accepted) - new_count if failure_kind is None else 0} if context.intent else {}),
        })
        if failure_kind is not None:
            # Stop this batch after a backend error. Only existing gap policy may open a later window.
            return _record(
                state, context, "evidence_acquisition", outcome, started,
                ids=tuple(ledger), evidence=tuple(ledger.values()), failure_kind=failure_kind,
                errors=(*state["errors"], error or outcome), termination=termination,
                phase_detail={"eligible_paper_ids": eligible, "attempts": attempts, "accepted_unique": len(ledger),
                              **offline_detail, **({"corpus_revision": revision, "skips": skips} if context.intent else {})},
            )
    status = "retrieved" if any(item["outcome"] == "retrieved" for item in attempts) else (
        "empty" if attempts else "unchanged_corpus" if skips else "no_accepted_evidence"
    )
    return _record(
        state, context, "evidence_acquisition", status, started,
        ids=tuple(ledger), evidence=tuple(ledger.values()), phase_detail={
            "eligible_paper_ids": eligible, "attempts": attempts, "accepted_unique": len(ledger),
            **offline_detail, **({"corpus_revision": revision, "skips": skips,
                "tool_remaining": context.budget.settings.max_tool_calls - context.budget.tool_calls,
                **_phase_remaining(context)} if context.intent else {}),
        },
    )


async def evidence_gap(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    budget = context.budget
    deps = context.dependencies
    started = monotonic()
    evidence, selection = await _current_context(state, deps.store)
    missing = state["missing"] if evidence else tuple(item.id for item in state["plan"])
    conflicts = state["coverage_conflicts"]
    can_follow = _can_discover(context) and budget.search_rounds < min(MAX_RESEARCH_ROUNDS, budget.settings.max_research_retries)
    phase = _phase_remaining(context)
    eligible = _eligibility(state, {}).eligible_paper_ids
    fixture = next((
        item for item in context.local_fixtures
        if item.binding.paper_id in eligible and (item.binding.paper_id, item.binding.slot) not in context.local_attempts
    ), None) if len(context.local_attempts) < MAX_LOCAL_IMPORTS and budget.tool_calls < budget.settings.max_tool_calls else None
    assessed = False
    if evidence and (can_follow or fixture) and phase["gap_remaining"] and phase["model_remaining"] > 3 and budget.take_model():
        context.gap_calls += 1
        try:
            missing, conflicts = await deps.evidence_roles.gaps(state["request"], state["plan"], evidence, state["candidates"], missing)
            assessed = True
        except Exception as exc:
            return _stop(state, context, "evidence_gap", "provider_error", started, failure_kind=_model_failure_kind(exc))
    elif evidence:
        can_follow = False
    detail = {**selection, "evidence_count": len(evidence), "missing_or_unconfirmed": missing,
              "possible_conflicts": conflicts, **_phase_remaining(context)}
    if fixture and missing and (assessed or (not evidence and isinstance(fixture, LocalFixturePDF))) and (
        monotonic() < budget.expires_at
    ):
        binding = fixture.binding
        context.local_attempts.add((binding.paper_id, binding.slot))
        try:
            if isinstance(fixture, AcademicLocalPDF):
                if not budget.take_tool():
                    return _stop(state, context, "evidence_gap", "tool_limit", started)
                if context.isolated_fixture_worker:
                    pages, chunks = await fixture.import_isolated_into(deps.store, budget.expires_at)
                else:
                    pages, chunks = await local_work(fixture.import_into, deps.store, budget.expires_at)
            else:
                pages, chunks = await local_work(fixture.import_into, deps.store)
        except PDFContainmentError:
            raise AcademicEvidenceInvalid("academic_pdf_worker_cleanup_unverified") from None
        except (OSError, ValueError):
            detail["local_import"] = {"paper_id": binding.paper_id, "outcome": "rejected", "attempts": len(context.local_attempts)}
        except Exception:
            detail["local_import"] = {"paper_id": binding.paper_id, "outcome": "storage_failure",
                                      "attempts": len(context.local_attempts)}
            return _record(state, context, "evidence_gap", "provider_error", started, termination="provider_error",
                           failure_kind="local_import_storage_failure", phase_detail=detail)
        else:
            detail["local_import"] = {"paper_id": binding.paper_id, "outcome": "imported", "attempts": len(context.local_attempts),
                                      "pages": pages, "chunks": chunks}
            return _record(state, context, "evidence_gap", "retrieve_imported", started, phase_detail=detail,
                           missing=missing, coverage_conflicts=conflicts)
    if can_follow and missing and _can_discover(context):
        budget.search_rounds += 1
        context.window_calls = 0
        prompt = InvestigationContext(
            tuple((item.id, item.objective) for item in state["plan"]), missing, _eligibility(state, {}),
        )
        return _record(state, context, "evidence_gap", "follow_up", started, phase_detail=detail,
                       missing=missing, coverage_conflicts=conflicts, messages=(*state["messages"], prompt))
    return _record(state, context, "evidence_gap", "finalize", started, phase_detail=detail, missing=missing, coverage_conflicts=conflicts)


async def synthesis(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    started = monotonic()
    evidence, selection = await _current_context(state, context.dependencies.store)
    if not evidence:
        return _record(state, context, "synthesis", "abstained_no_evidence", started, termination="search_limit")
    if context.budget.settings.max_model_calls - context.budget.model_calls < 2:
        return _stop(state, context, "synthesis", "model_limit", started)
    context.budget.take_model()
    try:
        answer = await context.dependencies.evidence_roles.synthesize(
            state["request"], state["plan"], evidence, state["candidates"], state["missing"], state["coverage_conflicts"],
        )
    except Exception as exc:
        return _stop(state, context, "synthesis", "provider_error", started, failure_kind=_model_failure_kind(exc))
    return _record(state, context, "synthesis", "drafted", started, answer=answer, synthesis_evidence=evidence,
                   phase_detail={**selection, "evidence_count": len(evidence), "model_remaining": (
                       context.budget.settings.max_model_calls - context.budget.model_calls
                   )})


async def final_verification(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    deps = context.dependencies
    started = monotonic()
    try:
        snapshot = state["synthesis_evidence"]
        ledger = await local_work(_current_evidence, state, deps.store, snapshot)
        if not ledger or ledger != snapshot:
            if deps.store.full_text_enabled and deps.store.corpus == "academic":
                raise AcademicEvidenceInvalid("academic_mixed_evidence_invalid")
            return _record(state, context, "final_verification", "snapshot_invalidated", started,
                           termination="provider_error", failure_kind="evidence_backend",
                           errors=(*state["errors"], "snapshot_invalidated"))
        if not context.budget.take_model():
            return _stop(state, context, "final_verification", "model_limit", started)
        # The revised plan always ends with the full user request. The semantic
        # verifier must assess its complete scope, including omitted planner clauses.
        scope = {"required_question_id": state["plan"][-1].id} if context.intent else {}
        claims = await deps.assessor.verify(
            state["request"], state["plan"], state["answer"], ledger, state["candidates"], state["missing"],
            state["coverage_conflicts"], **scope,
        )
        checked = _reconcile(state["plan"], claims, ledger)
    except (AcademicEvidenceInvalid, IndexOwnershipConflict):
        raise
    except AssessmentRejected as exc:
        return _record(state, context, "final_verification", "invalid_assessment", started,
                       termination="invalid_assessment", rejected_batch=(exc.claims, exc.citations))
    except Exception as exc:
        return _stop(state, context, "final_verification", "provider_error", started, failure_kind=_model_failure_kind(exc))
    if context.intent:
        required_id = state["plan"][-1].id
        complete_assessments = [claim for claim in checked if claim.subquestion_id == required_id]
        if len(complete_assessments) > 1:
            checked = tuple(
                replace(claim, assessment="insufficient")
                if claim.subquestion_id == required_id and claim.assessment == "supported" else claim
                for claim in checked
            )
    conflicts = {claim.subquestion_id for claim in checked if claim.assessment == "conflicting"}
    supported = tuple(claim for claim in checked if claim.assessment == "supported" and claim.subquestion_id not in conflicts)
    missing = _missing(state["plan"], supported)
    diagnostics = [
        {"claim_id": claim.claim_id, "subquestion_id": claim.subquestion_id, "evidence_ids": claim.evidence_ids,
         "assessment": claim.assessment if claim.assessment != "supported" or claim in supported else "conflicting"}
        for claim in checked
    ]
    return _record(state, context, "final_verification", "abstained_on_gaps" if missing else "supported", started,
                   claims=supported, missing=missing, termination="search_limit" if missing else "sufficient",
                   assessed_batch=(len(checked), sum(len(claim.evidence_ids) for claim in checked)),
                   phase_detail={"claim_assessments": diagnostics, "unresolved_objectives": missing,
                                 "selected_evidence_ids": tuple(item.evidence_id for item in ledger)})


def _compose(
    state: ResearchState, ledger: tuple[Evidence, ...], usage: Usage,
    reason: Termination, assessment_source: AssessmentSource,
) -> ResearchReport:
    claims = _reconcile(state["plan"], state["claims"], ledger)
    missing = _missing(state["plan"], claims)
    if reason == "sufficient" and missing:
        reason = "invalid_assessment"
    cited = {(item.paper_id, item.access_level) for item in ledger}
    references = tuple(
        Reference(paper.paper_id, paper.title, paper.year, paper.doi, paper.source_url, level)
        for paper in state["candidates"] for level in (paper.access_level, "full_text")
        if (paper.paper_id, level) in cited
    )
    status = "complete" if reason == "sufficient" else "partial" if ledger or reason in (
        "search_limit", "model_limit", "tool_limit",
    ) else "failed"
    limitations = ["Evidence is restricted to abstracts or labeled synthetic fixtures.",
                   "Source integrity does not establish semantic claim support."]
    if any(item.pdf is not None for item in ledger):
        limitations[0] = "Local full-text evidence consists of validated PDF excerpts. The entire paper was not assessed."
    if missing:
        limitations.append("Some objectives have insufficient or conflicting evidence.")
    if state["source_issues"]:
        limitations.append("Sources with ineligibility or unverified freshness are quarantined for this run.")
    if state["errors"]:
        limitations.append("One or more workflow operations returned errors.")
    return ResearchReport(
        state["request"].question, status, state["plan"], claims, assessment_source, ledger, references, missing,
        tuple(limitations), state["search_history"], usage, reason, state["source_issues"],
    )


async def report_composer(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    started = monotonic()
    validation_failed = False
    try:
        ledger = await local_work(_current_evidence, state, context.dependencies.store, state["evidence"])
    except Exception:
        if context.dependencies.store.full_text_enabled and context.dependencies.store.corpus == "academic":
            raise AcademicEvidenceInvalid("academic_mixed_evidence_invalid") from None
        ledger = ()
        validation_failed = True
        reason = "provider_error"
    else:
        reason = state["termination"] or "provider_error"
    if (context.dependencies.store.full_text_enabled and context.dependencies.store.corpus == "academic"
            and len(ledger) != len(state["evidence"])):
        raise AcademicEvidenceInvalid("academic_mixed_evidence_invalid")
    report = _compose(state, ledger, context.usage, reason, context.dependencies.assessor.source)
    if context.dependencies.evidence_roles is not None and report.missing_subquestions:
        report = replace(report, limitations=(
            *report.limitations, "The available evidence is insufficient for the unresolved objectives.",
        ))
    detail = None
    if context.retrieval_reuse is not None:
        retained = {item.evidence_id for item in ledger}
        detail = {"invalidated_evidence_count": (
            None if validation_failed else len({item.evidence_id for item in state["evidence"]} - retained)
        )}
    return _record(
        state, context, "report_composer", report.status, started, report=report,
        termination=report.termination, missing=report.missing_subquestions, phase_detail=detail,
    )


def _after_planner(state: ResearchState) -> Literal["investigator", "report_composer"]:
    return "report_composer" if state["termination"] else "investigator"


def _after_investigator(state: ResearchState) -> Literal["tool_execution", "verifier", "report_composer"]:
    if state["termination"]:
        return "report_composer"
    return "tool_execution" if state["pending"] else "verifier"


def _after_tool(state: ResearchState) -> Literal["tool_execution", "investigator", "report_composer"]:
    if state["termination"]:
        return "report_composer"
    return "tool_execution" if state["pending"] else "investigator"


def _after_discovery(state: ResearchState) -> str:
    if state["termination"]:
        return "report_composer"
    return "tool_execution" if state["pending"] else "candidate_selection"


def _after_discovery_tool(state: ResearchState, runtime: Runtime[_Context]) -> str:
    if state["termination"]:
        return "report_composer"
    context = runtime.context
    if context.window_calls >= context.dependencies.phase_policy.discovery_window or not _can_discover(context):
        return "candidate_selection"
    return "discovery"


def build_evidence_first_graph():
    graph = StateGraph(ResearchState, context_schema=_Context)
    for node in (planner, discovery, tool_execution, candidate_selection, evidence_acquisition,
                 evidence_gap, synthesis, final_verification, report_composer):
        graph.add_node(node)
    graph.add_edge(START, "planner")
    graph.add_conditional_edges("planner", lambda state: "report_composer" if state["termination"] else "discovery")
    graph.add_conditional_edges("discovery", _after_discovery)
    graph.add_conditional_edges("tool_execution", _after_discovery_tool)
    graph.add_edge("candidate_selection", "evidence_acquisition")
    graph.add_conditional_edges("evidence_acquisition", lambda state: (
        "report_composer" if state["termination"] else "evidence_gap"
    ))
    graph.add_conditional_edges("evidence_gap", lambda state: (
        "report_composer" if state["termination"] else
        "discovery" if state["trace"][-1].status == "follow_up" else
        "evidence_acquisition" if state["trace"][-1].status == "retrieve_imported" else "synthesis"
    ))
    graph.add_conditional_edges("synthesis", lambda state: "report_composer" if state["termination"] else "final_verification")
    graph.add_edge("final_verification", "report_composer")
    graph.add_edge("report_composer", END)
    return graph.compile()


def build_graph():
    graph = StateGraph(ResearchState, context_schema=_Context)
    for node in (planner, investigator, tool_execution, verifier, report_composer):
        graph.add_node(node)
    graph.add_edge(START, "planner")
    graph.add_conditional_edges("planner", _after_planner)
    graph.add_conditional_edges("investigator", _after_investigator)
    graph.add_conditional_edges("tool_execution", _after_tool)
    graph.add_conditional_edges("verifier", _after_planner)
    graph.add_edge("report_composer", END)
    return graph.compile()


async def run_research(
    request: ResearchRequest, dependencies: Dependencies, settings: Settings, *, recursion_limit: int | None = None,
    _local_fixtures: tuple[LocalFixturePDF, ...] = (), _academic_mixed: AcademicMixedEvidence | None = None,
    _offline_retrieval: Literal["dynamic", "recover_once"] | None = None,
    _offline_retrieval_reuse: bool = False,
) -> ResearchRun:
    if _offline_retrieval_reuse and (
        type(dependencies.registry) is not OfflineRetrievalRegistry
        or dependencies.registry.evidence_store is not dependencies.store
    ):
        raise ValueError("Offline retrieval reuse requires the graph's fictional evidence registry")
    if (_offline_retrieval is not None or _offline_retrieval_reuse) and (
        _offline_retrieval not in (None, "dynamic", "recover_once")
        or dependencies.store.corpus != "synthetic"
        or dependencies.evidence_roles is None
        or _local_fixtures or _academic_mixed is not None
        or type(dependencies.model) is not OpenAIProvider
        or not dependencies.model.uses_mock_transport
        or any(spec["function"]["name"] not in (SEARCH_NAME, RETRIEVE_NAME)
               for spec in dependencies.registry.specifications)
    ):
        raise ValueError("Offline retrieval experiments require fictional abstract tools and a mock model transport")
    if _academic_mixed is not None and (
        _local_fixtures or _academic_mixed.authorized is not True or _academic_mixed.trusted_offline_fixtures is not True
        or dependencies.store.corpus != "academic" or not dependencies.preserve_provider_rank
        or dependencies.discovery_search_strategy != "broad" or settings.allow_cloud_private_input
    ):
        raise ValueError("Academic mixed evidence requires the frozen controlled workflow")
    local_inputs = _academic_mixed.bindings if _academic_mixed is not None else _local_fixtures
    if getattr(dependencies.store, "full_text_enabled", False) != bool(local_inputs) or (
        _local_fixtures and (
            dependencies.store.corpus != "synthetic" or not dependencies.scientific_discovery
            or any(not isinstance(item, LocalFixturePDF) for item in _local_fixtures)
        )
    ):
        raise ValueError("Mixed evidence requires an authorized mixed-evidence entry point")
    if dependencies.scientific_discovery and dependencies.evidence_roles is None:
        raise ValueError("Scientific discovery requires the evidence-first graph")
    if dependencies.preserve_provider_rank and not dependencies.scientific_discovery:
        raise ValueError("Provider rank preservation requires scientific discovery")
    model_registry = getattr(dependencies.model, "tool_registry", dependencies.registry)
    if model_registry is not dependencies.registry or RETRIEVE_NAME not in dependencies.registry:
        raise ValueError("The graph requires the host model's paper and local evidence registry")
    started = monotonic()
    budget = RunBudget.start(settings)
    context = _Context(
        dependencies, budget, offline_retrieval=_offline_retrieval, local_fixtures=local_inputs,
        isolated_fixture_worker=_academic_mixed is not None and _academic_mixed.isolated_fixture_worker is True,
    )
    state: ResearchState = {
        "request": request, "plan": (), "messages": (), "proposals": (), "pending": (),
        "observations": (), "search_history": (), "candidates": (), "selected": (), "evidence": (), "source_issues": (),
        "claims": (), "missing": (), "coverage_conflicts": (), "synthesis_evidence": (), "answer": "", "usage": context.usage, "deadline": budget.expires_at,
        "termination": None, "errors": (), "trace": (), "report": None,
    }
    evidence_first = dependencies.evidence_roles is not None
    graph = build_evidence_first_graph() if evidence_first else build_graph()
    limit = recursion_limit if recursion_limit is not None else (
        settings.max_model_calls + settings.max_tool_calls + MAX_RESEARCH_ROUNDS + (16 if evidence_first else 5)
        + (2 * MAX_LOCAL_IMPORTS if local_inputs else 0)
    )
    deadline = asyncio.timeout_at(budget.expires_at)
    try:
        with synthetic_index_ownership(dependencies.store, exclusive=_offline_retrieval_reuse), tracing_context(enabled=False):
            if _offline_retrieval_reuse:
                context.retrieval_reuse = RetrievalReuse(settings.max_tool_calls)
            async with deadline, aclosing(graph.astream(
                state, {"recursion_limit": limit}, context=context, stream_mode="values",
            )) as stream:
                async for snapshot in stream:
                    state = snapshot
        if state["report"] is not None:
            return ResearchRun(
                state["report"], state["trace"], len(budget.candidate_ids), len(budget.selected_ids),
                round((monotonic() - started) * 1000, 2),
            )
        reason = "provider_error"
    except TimeoutError:
        reason = "deadline" if deadline.expired() else "provider_error"
    except GraphRecursionError:
        reason = "recursion_limit"
    except (AcademicEvidenceInvalid, IndexOwnershipConflict):
        raise
    except Exception:
        reason = "provider_error"
    # A hard stop leaves no time to recheck live evidence. Never return it as current.
    report = _compose(state, (), context.usage, reason, dependencies.assessor.source)
    elapsed_ms = round((monotonic() - started) * 1000, 2)
    trace = (*state["trace"], TraceEvent("workflow", reason, context.usage, elapsed_ms))
    return ResearchRun(report, trace, len(budget.candidate_ids), len(budget.selected_ids), elapsed_ms)
