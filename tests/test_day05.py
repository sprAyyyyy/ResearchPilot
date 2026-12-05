"""Offline StateGraph replay and real MCP plus Chroma integration."""

import asyncio
import json
from dataclasses import replace

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("chromadb")
pytest.importorskip("mcp")

from researchpilot.config import load_settings  # noqa: E402
from researchpilot.embeddings import FakeEmbedding  # noqa: E402
from researchpilot.mcp_integration.contracts import registry_for  # noqa: E402
from researchpilot.research_demo import ScriptedAssessor, ScriptedPlanner, demo  # noqa: E402
from researchpilot.research_graph import Dependencies, run_research  # noqa: E402
from researchpilot.research_report import Claim  # noqa: E402
from researchpilot.retrieval import ChromaEvidenceStore  # noqa: E402
from researchpilot.schemas import ModelReply, Paper, ResearchRequest, ToolCall  # noqa: E402

REQUEST = ResearchRequest("What is the fictional reported rank?", year_from=2020, max_papers=2)
PAPER = Paper("fixture-1", "Replay fixture", (), 2024, abstract="The sparse setup ranked first in this fiction.")
SETTINGS = load_settings({})


class Papers:
    def __init__(self, papers=(PAPER,)):
        self.papers = papers

    async def search_papers(self, query, year_from, year_to, limit):
        if self.papers is None:
            raise RuntimeError("private external provider failure")
        return self.papers

    async def get_paper(self, paper_id):
        return self.papers[0]


class Model:
    def __init__(self, *replies):
        self.replies = iter(replies)

    async def complete(self, messages):
        return next(self.replies, ModelReply(answer="Assess the replay evidence."))


class BothObjectives(ScriptedAssessor):
    async def assess(self, plan, answer, evidence):
        if not evidence:
            return ()
        return tuple(Claim(q.id, "Scripted source conclusion.", (evidence[0].evidence_id,), "supported") for q in plan)


def call(name, arguments, identifier="1"):
    return ModelReply(calls=(ToolCall(identifier, name, json.dumps(arguments)),))


def search(identifier="1"):
    return call("search_papers", {"query": "retrieval", "limit": 2}, identifier)


def retrieve(identifier="2"):
    return call("retrieve_evidence", {"query": "rank", "paper_ids": ["fixture-1"], "k": 1}, identifier)


@pytest.fixture
def dependencies(tmp_path):
    store = ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")

    def make(model=None, papers=(PAPER,), planner=None, assessor=None):
        return Dependencies(
            model or Model(search(), retrieve()), planner or ScriptedPlanner(), assessor or BothObjectives(),
            registry_for(Papers(papers), "synthetic", evidence=store), store,
        )

    return make


def run(dependencies, **settings):
    return asyncio.run(run_research(REQUEST, dependencies, replace(SETTINGS, **settings)))


def test_graph_stdio_chroma_research_route():
    result = asyncio.run(demo("research"))
    assert result.report.status == "complete"
    assert result.report.usage.additional_search_rounds == 1
    assert result.report.usage.model_calls == 6
    assert [event.tool for event in result.trace if event.tool] == [
        "search_papers", "retrieve_evidence", "search_papers", "retrieve_evidence",
    ]
    assert {item.paper_id for item in result.report.evidence} == {"fixture-1", "fixture-2"}
    assert [item.query for item in result.report.search_history] == ["sparse", "dense"]


def test_graph_normal_completion_and_report(dependencies):
    result = run(dependencies())
    report = result.report
    assert report.termination == "sufficient" and report.status == "complete"
    assert [item.id for item in report.plan] == ["q1", "q2"]
    assert report.usage.model_calls == 3 and report.usage.tool_calls == 2
    assert report.assessment_source == "scripted"
    assert report.references[0].paper_id == "fixture-1"
    assert json.loads(report.to_json())["findings"][0]["evidence_ids"] == [report.evidence[0].evidence_id]
    assert "Status: complete" in report.render()


@pytest.mark.parametrize("objectives", [
    (), ("one",), ("a", "b", "c", "d", "e"), ("A", "a"), ("valid", 123), ("valid", " "),
])
def test_invalid_plan(dependencies, objectives):
    class Invalid(ScriptedPlanner):
        async def plan(self, request):
            return objectives

    report = run(dependencies(planner=Invalid())).report
    assert (report.status, report.termination) == ("failed", "invalid_plan")
    assert report.usage == replace(report.usage, model_calls=0, tool_calls=0)


@pytest.mark.parametrize("objectives", [("a", "b", "c"), ("a", "b", "c", "d")])
def test_valid_plan_sizes(dependencies, objectives):
    class Planner(ScriptedPlanner):
        async def plan(self, request):
            return objectives

    report = run(dependencies(planner=Planner())).report
    assert len(report.plan) == len(objectives)
    assert report.status == "complete"


@pytest.mark.parametrize("papers", [(), (replace(PAPER, abstract=None),), (replace(PAPER, year=2010),),
                                    (replace(PAPER, is_retracted=True),), None])
def test_no_eligible_evidence_or_provider_failure(dependencies, papers):
    result = run(dependencies(papers=papers), max_research_retries=0)
    assert result.report.status == "partial" and not result.report.evidence
    assert result.report.missing_subquestions == ("q1", "q2")
    if papers is None:
        assert any(event.status == "tool_failure" for event in result.trace)
        assert "private external" not in repr(result)


def test_unknown_and_invalid_calls_count_against_budget(dependencies):
    model = Model(call("untrusted_tool", {}, "bad"), call("search_papers", {"query": "", "limit": 1}, "invalid"))
    result = run(dependencies(model=model), max_research_retries=0)
    assert result.report.usage.tool_calls == 2
    assert [(event.tool, event.status) for event in result.trace if event.tool] == [
        ("unrecognized_tool", "unknown_tool"), ("search_papers", "invalid_arguments"),
    ]


def test_duplicate_id_counts_but_never_executes_again(dependencies):
    result = run(dependencies(model=Model(search(), retrieve("1"))))
    assert result.report.termination == "duplicate_call_id"
    assert result.report.usage.tool_calls == 2
    assert len([event for event in result.trace if event.tool]) == 1


@pytest.mark.parametrize("assessment", ["fabricated", "insufficient", "conflicting"])
def test_claim_assessment_and_missing_evidence(dependencies, assessment):
    class Judge(ScriptedAssessor):
        async def assess(self, plan, answer, evidence):
            status = "supported" if assessment == "fabricated" else assessment
            ids = ("made-up-id",) if assessment == "fabricated" else (evidence[0].evidence_id,)
            claim = Claim("q1", "Uncertain claim.", ids, status)
            if assessment == "conflicting":
                return claim, replace(claim, assessment="supported")
            return (claim,)

    report = run(dependencies(assessor=Judge()), max_research_retries=0).report
    assert report.status == "partial" and report.missing_subquestions == ("q1", "q2")
    (finding,) = report.findings
    if assessment == "fabricated":
        assert finding.assessment == "insufficient" and not finding.evidence_ids
    else:
        assert finding.assessment == assessment


@pytest.mark.parametrize("attribute", ["excerpt", "content_sha256"])
def test_graph_rejects_tampered_source_span(dependencies, monkeypatch, attribute):
    deps = dependencies()
    original = deps.store.retrieve_evidence

    def tamper(*args, **kwargs):
        result = original(*args, **kwargs)
        return replace(result, evidence=tuple(replace(item, **{attribute: "tampered"}) for item in result.evidence))

    monkeypatch.setattr(deps.store, "retrieve_evidence", tamper)
    result = run(deps, max_research_retries=0)
    assert not result.report.evidence
    assert any(event.tool == "retrieve_evidence" and event.status == "tool_failure" for event in result.trace)


@pytest.mark.parametrize(("settings", "reason", "model", "tool"), [
    ({"max_model_calls": 1}, "model_limit", 1, 1),
    ({"max_tool_calls": 1}, "tool_limit", 2, 1),
    ({"max_research_retries": 0}, "search_limit", 1, 0),
])
def test_budget_limits(dependencies, settings, reason, model, tool):
    deps = dependencies(model=Model() if reason == "search_limit" else None)
    report = run(deps, **settings).report
    assert report.termination == reason
    assert (report.usage.model_calls, report.usage.tool_calls) == (model, tool)


def test_planner_and_verifier_model_attempts_share_budget(dependencies):
    class Planner(ScriptedPlanner):
        uses_model = True

    class Judge(BothObjectives):
        uses_model = True
        source = "model"

    report = run(dependencies(planner=Planner(), assessor=Judge()), max_model_calls=4).report
    assert report.termination == "model_limit" and report.usage.model_calls == 4
    report = run(dependencies(planner=Planner(), assessor=Judge()), max_model_calls=5).report
    assert report.termination == "sufficient" and report.usage.model_calls == 5


def test_graph_timeout_cancellation_and_recursion(dependencies):
    async def test():
        entered = asyncio.Event()

        class Slow:
            async def complete(self, messages):
                entered.set()
                await asyncio.sleep(30)

        result = await run_research(REQUEST, dependencies(model=Slow()), replace(SETTINGS, run_timeout_seconds=1))
        assert result.report.termination == "deadline" and result.report.usage.model_calls == 1
        entered.clear()
        task = asyncio.create_task(run_research(REQUEST, dependencies(model=Slow()), SETTINGS))
        await asyncio.wait_for(entered.wait(), timeout=10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        limited = await run_research(REQUEST, dependencies(), SETTINGS, recursion_limit=1)
        assert limited.report.termination == "recursion_limit" and limited.report.status == "failed"

    asyncio.run(test())


def test_independent_run_state_and_retry_cap(dependencies):
    first = run(dependencies())
    second = run(dependencies())
    assert first.report.to_json() == second.report.to_json()
    empty = run(dependencies(model=Model()), max_research_retries=99)
    assert empty.report.termination == "search_limit"
    assert empty.report.usage.additional_search_rounds == 2
    assert not empty.report.evidence


def test_host_enforces_tool_filter_and_count_when_provider_overreturns(dependencies):
    papers = (replace(PAPER, paper_id="fixture-old", year=2021), PAPER, replace(PAPER, paper_id="fixture-2"))
    model = Model(
        call("search_papers", {"query": "rank", "limit": 1, "year_from": 2024}),
        call("retrieve_evidence", {"query": "rank", "paper_ids": ["fixture-2"], "k": 1}, "unused"),
        retrieve("accepted"),
    )
    result = run(dependencies(model=model, papers=papers))
    assert result.report.status == "complete"
    assert result.report.search_history[0].year_from == 2024
    assert result.report.search_history[0].limit == 1
    assert {item.paper_id for item in result.report.evidence} == {"fixture-1"}
    assert any(event.status == "invalid_arguments" for event in result.trace)


def test_final_ledger_revalidates_after_assessment(dependencies):
    class InvalidatingJudge(BothObjectives):
        async def assess(self, plan, answer, evidence):
            claims = await super().assess(plan, answer, evidence)
            await asyncio.to_thread(deps.store.ingest, replace(PAPER, abstract="A newly published revision."))
            return claims

    deps = dependencies(assessor=InvalidatingJudge())
    result = run(deps)
    assert result.report.status != "complete"
    assert not result.report.evidence and not result.report.references
    assert all(claim.assessment == "insufficient" and not claim.evidence_ids for claim in result.report.findings)


def test_cumulative_sources_cannot_be_replaced_after_invalidation(dependencies):
    deps = dependencies(model=Model(
        search(), search("retraction"), search("new"), retrieve("last"),
        call("retrieve_evidence", {"query": "rank", "paper_ids": ["fixture-2"], "k": 1}, "replacement"),
    ))
    papers = iter(((PAPER,), (replace(PAPER, is_retracted=True),), (replace(PAPER, paper_id="fixture-2"),)))

    class ChangingPapers(Papers):
        async def search_papers(self, query, year_from, year_to, limit):
            return next(papers)

    deps = replace(deps, registry=registry_for(ChangingPapers(), "synthetic", evidence=deps.store))
    request = replace(REQUEST, max_papers=1)
    result = asyncio.run(run_research(request, deps, replace(SETTINGS, max_research_retries=0)))
    assert (result.candidate_count, result.selected_count) == (2, 1)
    assert not result.report.evidence
    assert [event.status for event in result.trace if event.tool == "retrieve_evidence"] == [
        "invalid_arguments", "invalid_arguments",
    ]
    assert [event.argument_diagnostic.code for event in result.trace if event.tool == "retrieve_evidence"] == [
        "quarantined_id", "unindexed_or_unselected_id",
    ]


def test_cumulative_candidates_and_sources_are_hard_capped(dependencies):
    papers = tuple(replace(PAPER, paper_id=f"fixture-{index}") for index in range(1, 23))
    model = Model(call("search_papers", {"query": "rank", "limit": 20}))
    deps = dependencies(model=model, papers=papers)
    result = asyncio.run(run_research(
        replace(REQUEST, max_papers=20), deps, replace(SETTINGS, max_research_retries=0),
    ))
    assert (result.candidate_count, result.selected_count) == (20, 8)


def test_failed_planner_and_assessor_attempts_are_counted(dependencies):
    class BrokenPlanner(ScriptedPlanner):
        uses_model = True

        async def plan(self, request):
            raise RuntimeError("private planner error")

    class BrokenAssessor(BothObjectives):
        uses_model = True

        async def assess(self, plan, answer, evidence):
            raise RuntimeError("private assessor error")

    planning = run(dependencies(planner=BrokenPlanner()), max_model_calls=1).report
    assessment = run(dependencies(assessor=BrokenAssessor()), max_model_calls=4).report
    assert (planning.status, planning.termination, planning.usage.model_calls) == ("failed", "provider_error", 1)
    assert (assessment.status, assessment.termination, assessment.usage.model_calls) == ("partial", "provider_error", 4)
    assert "private" not in planning.to_json() + assessment.to_json()


def test_graph_stdio_chroma_partial_route():
    result = asyncio.run(demo("partial"))
    assert (result.report.status, result.report.termination) == ("partial", "search_limit")
    assert result.report.usage.additional_search_rounds == 2
    assert result.report.missing_subquestions == ("q2",)
    assert (result.candidate_count, result.selected_count) == (1, 1)
    assert [event.status for event in result.trace if event.node == "verifier"] == [
        "research_again", "research_again", "search_limit",
    ]


@pytest.mark.parametrize("scenario", ["normal", "deadline", "provider_error", "recursion_limit", "cancel"])
def test_graph_owned_mcp_context_reaps_process(monkeypatch, tmp_path, scenario):
    import mcp.client.stdio

    from researchpilot.mcp_integration.client import MCPAcademicProvider
    from researchpilot.research_demo import ScriptedInvestigator

    spawn = mcp.client.stdio._create_platform_compatible_process
    children = []

    async def observe(**kwargs):
        child = await spawn(**kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(mcp.client.stdio, "_create_platform_compatible_process", observe)
    store = ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")

    async def exercise():
        entered = asyncio.Event()

        class Failure:
            async def complete(self, messages):
                entered.set()
                if scenario == "provider_error":
                    raise RuntimeError("private provider detail")
                await asyncio.sleep(30)

        async def owner():
            provider = MCPAcademicProvider()
            async with provider.connect():
                registry = registry_for(provider, provider.mode, evidence=store)
                model = ScriptedInvestigator(registry, "normal") if scenario == "normal" else Failure()
                deps = Dependencies(model, ScriptedPlanner(), ScriptedAssessor(), registry, store)
                return await run_research(
                    REQUEST, deps, replace(SETTINGS, run_timeout_seconds=1) if scenario == "deadline" else SETTINGS,
                    recursion_limit=1 if scenario == "recursion_limit" else None,
                )

        if scenario == "cancel":
            task = asyncio.create_task(owner())
            await asyncio.wait_for(entered.wait(), timeout=10)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            result = await owner()
            assert result.report.termination == ("sufficient" if scenario == "normal" else scenario)
            assert "private provider detail" not in repr(result)

    asyncio.run(exercise())
    (child,) = children
    assert child.returncode is not None
    assert child.stdin._stream.is_closing()
    assert child.stdout._stream.at_eof()


def test_text_report_provenance_and_no_fabricated_citations(dependencies):
    report = run(dependencies()).report
    text = report.render()
    item = report.evidence[0]
    assert "Status: complete (sufficient)" in text
    assert "Assessment source: scripted" in text
    assert "do not establish scientific support" in text
    assert f"Evidence: {item.evidence_id}" in text
    assert f"{item.paper_id} — Replay fixture (2024, synthetic data)" in text
    assert "Missing subquestions: none" in text
    assert "Usage: 3 model calls, 2 tool calls, 0 additional search rounds" in text

    valid = report.findings[0]
    model_report = replace(
        report, status="partial", assessment_source="model", termination="search_limit",
        missing_subquestions=("q2",), findings=(
            replace(valid, assessment="conflicting"),
            replace(valid, subquestion_id="q2", evidence_ids=("fabricated-id",)),
        ),
        references=(*report.references, replace(report.references[0], paper_id="unverified-reference")),
    )
    text = model_report.render()
    assert "Status: partial (search_limit)" in text and "Assessment source: model" in text
    assert "[conflicting] q1" in text and "[insufficient] q2" in text
    assert "Missing subquestions: q2" in text
    assert "fabricated-id" not in text and "unverified-reference" not in text

    failed = replace(
        report, status="failed", assessment_source="manual", termination="provider_error",
        evidence=(), missing_subquestions=("q1", "q2"),
    )
    text = failed.render()
    assert "Status: failed (provider_error)" in text and "Assessment source: manual" in text
    assert "[insufficient] q1" in text and "References\n- None" in text
    assert item.evidence_id not in text and "Missing subquestions: q1, q2" in text


@pytest.mark.parametrize("valid", [False, True])
def test_constructed_two_search_eligibility_reproduction(dependencies, valid):
    model_calls = []

    class Investigator:
        async def complete(self, messages):
            step = len(model_calls)
            model_calls.append(step)
            if step < 2:
                return call("search_papers", {"query": f"rank {step}", "limit": 2}, f"search-{step}")
            if step == 2:
                latest = messages[-1]
                assert [paper.paper_id for paper in latest.papers] == ["fixture-3", "fixture-4"]
                eligibility = latest.retrieval_eligibility
                assert eligibility.selection_limit == 2
                assert eligibility.candidate_paper_ids == ("fixture-1", "fixture-2", "fixture-3", "fixture-4")
                assert eligibility.eligible_paper_ids == ("fixture-1", "fixture-3")
                assert eligibility.unavailable_paper_ids == ("fixture-2", "fixture-4")
                return call("retrieve_evidence", {
                    "query": "rank", "paper_ids": ["fixture-3" if valid else "fixture-4"], "k": 1,
                }, "retrieval")
            assert valid and messages[-1].retrieval.evidence[0].paper_id == "fixture-3"
            return ModelReply(answer="Assess the fictional evidence.")

    first = (PAPER, replace(PAPER, paper_id="fixture-2", abstract=None))
    second = tuple(replace(PAPER, paper_id=f"fixture-{i}") for i in (3, 4))
    batches = iter((first, second))

    class ChangingPapers(Papers):
        async def search_papers(self, query, year_from, year_to, limit):
            return next(batches)

    deps = dependencies(model=Investigator())
    deps = replace(deps, registry=registry_for(ChangingPapers(), "synthetic", evidence=deps.store), strict_model_output=True)
    result = run(deps)
    if valid:
        assert result.report.status == "complete"
        assert [item.paper_id for item in result.report.evidence] == ["fixture-3"]
        assert len(model_calls) == 4
    else:
        assert result.report.termination == "provider_error"
        assert len(model_calls) == 3 and not result.report.evidence
        rejected = result.trace[-2]
        assert rejected.call_ordinal == 3 and rejected.eligible_id_count == 2
        assert rejected.argument_diagnostic.code == "unindexed_or_unselected_id"
        assert rejected.argument_diagnostic.canonical_ids_valid is True
        assert rejected.argument_diagnostic.selected_membership_valid is False


def test_failed_refresh_removes_prior_index_eligibility(dependencies, monkeypatch):
    papers = iter(((PAPER,), (replace(PAPER, abstract="Changed public test abstract."),)))
    snapshots = []

    class RefreshingPapers(Papers):
        async def search_papers(self, query, year_from, year_to, limit):
            return next(papers)

    class Investigator:
        async def complete(self, messages):
            snapshots.append(messages[-1].retrieval_eligibility)
            if len(snapshots) <= 2:
                return search(f"search-{len(snapshots)}")
            return retrieve()

    deps = dependencies(model=Investigator())
    ingest = deps.store.ingest

    def fail_refresh(paper):
        if paper != PAPER:
            raise RuntimeError("private index detail")
        return ingest(paper)

    monkeypatch.setattr(deps.store, "ingest", fail_refresh)
    deps = replace(deps, registry=registry_for(RefreshingPapers(), "synthetic", evidence=deps.store), strict_model_output=True)
    result = run(deps)
    assert snapshots[1].eligible_paper_ids == ("fixture-1",)
    assert snapshots[2].eligible_paper_ids == ()
    assert snapshots[2].unavailable_paper_ids == ("fixture-1",)
    assert any(event.failure_kind == "evidence_backend" for event in result.trace)
    assert "private index detail" not in repr(result)
    assert result.selected_count == 1 and not result.report.evidence
