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
            return (Claim("q1", "Uncertain claim.", ids, status),)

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
    class Slow:
        async def complete(self, messages):
            await asyncio.sleep(30)

    async def test():
        result = await run_research(REQUEST, dependencies(model=Slow()), replace(SETTINGS, run_timeout_seconds=0.1))
        assert result.report.termination == "deadline" and result.report.usage.model_calls == 1
        task = asyncio.create_task(run_research(REQUEST, dependencies(model=Slow()), SETTINGS))
        await asyncio.sleep(0.05)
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
