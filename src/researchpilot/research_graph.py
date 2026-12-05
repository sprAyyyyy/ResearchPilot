"""Bounded LangGraph orchestration for paper tools and local evidence."""

import asyncio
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
from .retrieval import ChromaEvidenceStore, Evidence, RetrievalResult, evidence_in_scope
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


class Planner(Protocol):
    uses_model: bool

    async def plan(self, request: ResearchRequest) -> tuple[str, ...]: ...


class Assessor(Protocol):
    uses_model: bool
    source: AssessmentSource

    async def assess(
        self, plan: tuple[Subquestion, ...], answer: str, evidence: tuple[Evidence, ...],
    ) -> tuple[Claim, ...]: ...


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


@dataclass(slots=True)
class _Context:
    dependencies: Dependencies
    budget: RunBudget

    @property
    def usage(self) -> Usage:
        budget = self.budget
        return Usage(budget.model_calls, budget.tool_calls, budget.search_rounds)


def _record(state, context, node, status, started, *, tool=None, ids=(), rejected_batch=None, assessed_batch=None,
            call_ordinal=None, eligible_id_count=None, argument_diagnostic=None, failure_kind=None, **updates):
    usage = context.usage
    event = TraceEvent(node, status, usage, round((monotonic() - started) * 1000, 2), tool, ids, rejected_batch, assessed_batch,
                       call_ordinal, eligible_id_count, argument_diagnostic, failure_kind)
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
            if context.dependencies.strict_model_output and len(reply.calls) != 1:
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
    search: SearchArguments | None, budget: RunBudget,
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
        elif paper.paper_id in budget.selected_ids or len(budget.selected_ids) < min(request.max_papers, MAX_SELECTED):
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
    if deps.strict_model_output and result.error in {"invalid_arguments", "unknown_tool"}:
        termination = "provider_error"
    return _record(
        state, context, "tool_execution", issue.status if issue is not None else result.error or (
            "index_ingestion_failed" if index_failed else "ok"
        ), started,
        tool=name, ids=tuple(item.evidence_id for item in verified),
        call_ordinal=context.budget.tool_calls, eligible_id_count=eligible_count,
        argument_diagnostic=diagnostic, failure_kind=failure_kind,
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
        "claims": (), "missing": (), "answer": "", "usage": context.usage, "deadline": budget.expires_at,
        "termination": None, "errors": (), "trace": (), "report": None,
    }
    limit = recursion_limit if recursion_limit is not None else (
        settings.max_model_calls + settings.max_tool_calls + MAX_RESEARCH_ROUNDS + 5
    )
    deadline = asyncio.timeout_at(budget.expires_at)
    try:
        with tracing_context(enabled=False):
            async with deadline, aclosing(build_graph().astream(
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
