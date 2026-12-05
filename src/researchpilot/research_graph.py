"""Bounded LangGraph orchestration for paper tools and local evidence."""

import asyncio
import json
import re
from contextlib import aclosing
from dataclasses import dataclass, replace
from time import monotonic
from typing import Literal, Protocol, TypedDict

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context

from .academic import normalize_doi
from .agent import RunBudget
from .config import Settings
from .documents import ingest_abstract
from .local_work import local_work
from .model_research import AssessmentRejected
from .providers import ModelProvider, ModelResponseError, ModelTransportError
from .research_report import AssessmentSource, Claim, Reference, ResearchReport, Subquestion, Termination, Usage
from .retrieval import MAX_QUERY_LENGTH, ChromaEvidenceStore, Evidence, RetrievalResult, evidence_in_scope
from .schemas import (
    ACADEMIC_FATAL_CODES, InvestigationContext, Message, Paper, ResearchRequest, RetrievalEligibility, SourceIssue, ToolCall, ToolResult,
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


@dataclass(slots=True)
class _Context:
    dependencies: Dependencies
    budget: RunBudget
    investigation_calls: int = 0
    window_calls: int = 0
    gap_calls: int = 0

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
    plan = tuple(Subquestion(f"q{index}", text.strip()) for index, text in enumerate(objectives, 1))
    missing = tuple(item.id for item in plan)
    prompt = InvestigationContext(tuple((item.id, item.objective) for item in plan), missing, _eligibility(state, {}))
    return _record(
        state, context, "planner", "planned", started,
        plan=plan, missing=missing, messages=(state["request"], prompt),
    )


async def investigator(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    started = monotonic()
    if not context.budget.take_model():
        return _stop(state, context, "investigator", "model_limit", started)
    try:
        reply = await context.dependencies.model.complete(state["messages"])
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
        validate_text(reply.answer, "Investigator draft", 12_000)
        reply.answer.encode()
    except Exception as exc:
        return _stop(state, context, "investigator", "provider_error", started, failure_kind=_model_failure_kind(exc))
    return _record(state, context, "investigator", "draft", started, answer=reply.answer)


def _in_scope(request: ResearchRequest, record: Paper | Evidence) -> bool:
    return evidence_in_scope(record.year, record.is_retracted, request.year_from, request.year_to)


def _stage_papers(
    state: ResearchState, store: ChromaEvidenceStore, papers: tuple[Paper, ...],
    search: SearchArguments | None, budget: RunBudget, *, defer_selection: bool = False,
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
        if known == paper and (paper.paper_id in selected or source is None):
            continue
        sources = {key: item for key, item in sources.items() if item.paper_id != paper.paper_id}
        if source is None:
            selected.pop(paper.paper_id, None)
        elif paper.paper_id in budget.selected_ids or (
            not defer_selection and len(budget.selected_ids) < min(request.max_papers, MAX_SELECTED)
        ):
            # Reserve before indexing. Failed or cancelled writes cannot free a source slot.
            budget.selected_ids.add(paper.paper_id)
            try:
                if store.ingest(paper):
                    selected[paper.paper_id] = None
                else:
                    selected.pop(paper.paper_id, None)
            except Exception:
                selected.pop(paper.paper_id, None)
                index_failed = True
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
    if name in (SEARCH_NAME, "search_papers"):
        try:
            search = parse_search_arguments(call.arguments, request)
            history = (*history, search)
        except (ValueError, TypeError, RecursionError):
            result = ToolResult(call.call_id, error="invalid_arguments")
    if result is None:
        result = await deps.registry.execute(call, request)
    updates = {}
    verified = ()
    index_failed = False
    try:
        if result.papers:
            candidates, selected, evidence, observed, issues, index_failed = await local_work(
                _stage_papers, state, deps.store, result.papers, search, context.budget,
                defer_selection=deps.evidence_roles is not None,
            )
            updates = {"candidates": candidates, "selected": selected, "evidence": evidence, "source_issues": issues}
            result = replace(result, papers=observed)
        if result.retrieval is not None:
            verified = await local_work(_current_evidence, state, deps.store, result.retrieval.evidence)
            if len(verified) != len(result.retrieval.evidence):
                result = ToolResult(call.call_id, error="tool_failure")
                verified = ()
            else:
                result = replace(result, retrieval=RetrievalResult(deps.store.corpus, verified))
                by_id = {item.evidence_id: item for item in (*state["evidence"], *verified)}
                updates["evidence"] = tuple(by_id.values())
    except Exception:
        result = ToolResult(call.call_id, error="tool_failure")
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
    result = replace(result, retrieval_eligibility=_eligibility(state, updates))
    termination = result.error if result.error in ACADEMIC_FATAL_CODES else None
    if (deps.strict_model_output or deps.evidence_roles is not None) and result.error in {"invalid_arguments", "unknown_tool"}:
        termination = "provider_error"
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
             "eligible_paper_ids": result.retrieval_eligibility.eligible_paper_ids}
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


def _select_candidates(state: ResearchState, store: ChromaEvidenceStore, budget: RunBudget):
    query = _tokens(state["request"].question)
    objectives = tuple(_tokens(item.objective) for item in state["plan"] if item.id in state["missing"])
    eligible = dict.fromkeys(state["selected"])
    quarantine = {item.paper_id for item in state["source_issues"]}
    ranked = []
    decisions = []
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
    for score, paper in sorted(ranked, key=lambda entry: (-entry[0], entry[1].paper_id)):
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
        decisions.append({"paper_id": key, "score": score, "decision": decision})
    return tuple(eligible), decisions


async def candidate_selection(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    started = monotonic()
    selected, decisions = await local_work(_select_candidates, state, context.dependencies.store, context.budget)
    return _record(state, context, "candidate_selection", "ranked", started, selected=selected, phase_detail={
        "candidates": decisions, "eligible_paper_ids": selected, **_phase_remaining(context),
    })


def _retrieval_queries(state: ResearchState) -> tuple[str, ...]:
    question = " ".join(state["request"].question.split())
    objectives = [" ".join(item.objective.split()) for item in state["plan"] if item.id in state["missing"]]
    focused = " ".join(objectives)
    return tuple(dict.fromkeys(value[:MAX_QUERY_LENGTH].strip() for value in (question, focused) if value.strip()))


async def evidence_acquisition(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    deps = context.dependencies
    started = monotonic()
    ledger = {
        item.evidence_id: item
        for item in await local_work(_current_evidence, state, deps.store, state["evidence"])
    }
    eligible = _eligibility(state, {}).eligible_paper_ids
    attempts = []
    queries = _retrieval_queries(state)[:deps.phase_policy.retrieval_queries_per_window] if eligible else ()
    bounded = dict.fromkeys([await local_work(deps.store.bound_host_query, query) for query in queries])
    for query in bounded:
        if not query:
            continue
        if monotonic() >= context.budget.expires_at or not context.budget.take_tool():
            break
        # Internal invocation uses registry validation without adding an assistant call or tool message.
        call = ToolCall("host-evidence", RETRIEVE_NAME, json.dumps({"query": query, "paper_ids": eligible, "k": 4}))
        result = await deps.registry.execute(call, state["request"])
        proposals = result.retrieval.evidence if result.retrieval else ()
        accepted = await local_work(_current_evidence, state, deps.store, proposals)
        ledger.update((item.evidence_id, item) for item in accepted)
        attempts.append({
            "initiator": "host", "tool_ordinal": context.budget.tool_calls,
            "query": query, "retrieved_evidence_ids": tuple(item.evidence_id for item in proposals),
            "accepted": len(accepted), "rejected": len(proposals) - len(accepted), "error": result.error,
        })
    return _record(
        state, context, "evidence_acquisition", "retrieved" if ledger else "no_accepted_evidence", started,
        ids=tuple(ledger), evidence=tuple(ledger.values()), phase_detail={
            "eligible_paper_ids": eligible, "attempts": attempts, "accepted_unique": len(ledger),
        },
    )


async def evidence_gap(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    budget = context.budget
    deps = context.dependencies
    started = monotonic()
    evidence = state["evidence"][:MAX_SYNTHESIS_EVIDENCE]
    missing = tuple(item.id for item in state["plan"])
    conflicts = state["coverage_conflicts"]
    can_follow = _can_discover(context) and budget.search_rounds < min(MAX_RESEARCH_ROUNDS, budget.settings.max_research_retries)
    phase = _phase_remaining(context)
    if evidence and can_follow and phase["gap_remaining"] and phase["model_remaining"] > 3 and budget.take_model():
        context.gap_calls += 1
        try:
            missing, conflicts = await deps.evidence_roles.gaps(state["request"], state["plan"], evidence, state["candidates"], missing)
        except Exception as exc:
            return _stop(state, context, "evidence_gap", "provider_error", started, failure_kind=_model_failure_kind(exc))
    elif evidence:
        can_follow = False
    detail = {"evidence_count": len(evidence), "missing_or_unconfirmed": missing,
              "possible_conflicts": conflicts, **_phase_remaining(context)}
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
    evidence = state["evidence"][:MAX_SYNTHESIS_EVIDENCE]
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
    return _record(state, context, "synthesis", "drafted", started, answer=answer,
                   phase_detail={"evidence_count": len(evidence), "model_remaining": (
                       context.budget.settings.max_model_calls - context.budget.model_calls
                   )})


async def final_verification(state: ResearchState, runtime: Runtime[_Context]):
    context = runtime.context
    deps = context.dependencies
    started = monotonic()
    try:
        ledger = await local_work(_current_evidence, state, deps.store, state["evidence"][:MAX_SYNTHESIS_EVIDENCE])
        if not ledger:
            return _record(state, context, "final_verification", "abstained_no_current_evidence", started,
                           evidence=(), termination="search_limit")
        if not context.budget.take_model():
            return _stop(state, context, "final_verification", "model_limit", started)
        claims = await deps.assessor.verify(
            state["request"], state["plan"], state["answer"], ledger, state["candidates"], state["missing"],
            state["coverage_conflicts"],
        )
        checked = _reconcile(state["plan"], claims, ledger)
    except AssessmentRejected as exc:
        return _record(state, context, "final_verification", "invalid_assessment", started,
                       termination="invalid_assessment", rejected_batch=(exc.claims, exc.citations))
    except Exception as exc:
        return _stop(state, context, "final_verification", "provider_error", started, failure_kind=_model_failure_kind(exc))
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
                   phase_detail={"claim_assessments": diagnostics, "unresolved_objectives": missing})


def _compose(
    state: ResearchState, ledger: tuple[Evidence, ...], usage: Usage,
    reason: Termination, assessment_source: AssessmentSource,
) -> ResearchReport:
    claims = _reconcile(state["plan"], state["claims"], ledger)
    missing = _missing(state["plan"], claims)
    if reason == "sufficient" and missing:
        reason = "invalid_assessment"
    cited = {item.paper_id for item in ledger}
    references = tuple(
        Reference(paper.paper_id, paper.title, paper.year, paper.doi, paper.source_url, paper.access_level)
        for paper in state["candidates"] if paper.paper_id in cited
    )
    status = "complete" if reason == "sufficient" else "partial" if ledger or reason in (
        "search_limit", "model_limit", "tool_limit",
    ) else "failed"
    limitations = ["Evidence is restricted to abstracts or labeled synthetic fixtures.",
                   "Source integrity does not establish semantic claim support."]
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
    try:
        ledger = await local_work(_current_evidence, state, context.dependencies.store, state["evidence"])
    except Exception:
        ledger = ()
        reason = "provider_error"
    else:
        reason = state["termination"] or "provider_error"
    report = _compose(state, ledger, context.usage, reason, context.dependencies.assessor.source)
    if context.dependencies.evidence_roles is not None and report.missing_subquestions:
        report = replace(report, limitations=(
            *report.limitations, "The available evidence is insufficient for the unresolved objectives.",
        ))
    return _record(
        state, context, "report_composer", report.status, started, report=report,
        termination=report.termination, missing=report.missing_subquestions,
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
    graph.add_edge("evidence_acquisition", "evidence_gap")
    graph.add_conditional_edges("evidence_gap", lambda state: (
        "report_composer" if state["termination"] else
        "discovery" if state["trace"][-1].status == "follow_up" else "synthesis"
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
) -> ResearchRun:
    model_registry = getattr(dependencies.model, "tool_registry", dependencies.registry)
    if model_registry is not dependencies.registry or RETRIEVE_NAME not in dependencies.registry:
        raise ValueError("The graph requires the host model's paper and local evidence registry")
    started = monotonic()
    budget = RunBudget.start(settings)
    context = _Context(dependencies, budget)
    state: ResearchState = {
        "request": request, "plan": (), "messages": (), "proposals": (), "pending": (),
        "observations": (), "search_history": (), "candidates": (), "selected": (), "evidence": (), "source_issues": (),
        "claims": (), "missing": (), "coverage_conflicts": (), "answer": "", "usage": context.usage, "deadline": budget.expires_at,
        "termination": None, "errors": (), "trace": (), "report": None,
    }
    evidence_first = dependencies.evidence_roles is not None
    graph = build_evidence_first_graph() if evidence_first else build_graph()
    limit = recursion_limit if recursion_limit is not None else (
        settings.max_model_calls + settings.max_tool_calls + MAX_RESEARCH_ROUNDS + (16 if evidence_first else 5)
    )
    deadline = asyncio.timeout_at(budget.expires_at)
    try:
        with tracing_context(enabled=False):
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
    except Exception:
        reason = "provider_error"
    # A hard stop leaves no time to recheck live evidence. Never return it as current.
    report = _compose(state, (), context.usage, reason, dependencies.assessor.source)
    elapsed_ms = round((monotonic() - started) * 1000, 2)
    trace = (*state["trace"], TraceEvent("workflow", reason, context.usage, elapsed_ms))
    return ResearchRun(report, trace, len(budget.candidate_ids), len(budget.selected_ids), elapsed_ms)
