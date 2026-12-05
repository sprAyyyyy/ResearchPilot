"""Constructed offline failure patterns, independent of the RRF incident answer."""

import asyncio
import json
from contextlib import closing
from dataclasses import replace

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("chromadb")
pytest.importorskip("mcp")

from researchpilot.config import load_settings  # noqa: E402
from researchpilot.documents import Chunking  # noqa: E402
from researchpilot.embeddings import FakeEmbedding  # noqa: E402
from researchpilot.mcp_integration.contracts import registry_for  # noqa: E402
from researchpilot.providers import ModelTransportError, _encode_message  # noqa: E402
from researchpilot.research_graph import Dependencies, PhasePolicy, run_research  # noqa: E402
from researchpilot.research_report import Claim  # noqa: E402
from researchpilot.retrieval import ChromaEvidenceStore, RetrievalResult  # noqa: E402
from researchpilot.schemas import FatalAcademicError, ModelReply, Paper, ResearchRequest, ToolCall, ToolResult  # noqa: E402

QUESTION = ResearchRequest("What happened in the fictional magnetic rotor experiment?", max_papers=1)
EARLY = Paper("fixture-early", "Distant clouds", (), 2015, abstract="Cloud types appear during winter.")
LATE = Paper("fixture-late", "Magnetic rotor experiment", (), 2017,
             abstract="The fictional magnetic rotor experiment observed a slower rotation.")


class Planner:
    uses_model = True

    async def plan(self, request):
        return ("Identify the magnetic rotor observation", "Explain the measured rotation outcome")


class Papers:
    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.calls = 0

    async def search_papers(self, query, year_from, year_to, limit):
        step = self.calls
        self.calls += 1
        result = self.outcomes[min(step, len(self.outcomes) - 1)]
        if isinstance(result, Exception):
            raise result
        return result


class Investigator:
    def __init__(self, draft_at=None, fail=False):
        self.calls = 0
        self.draft_at = draft_at
        self.fail = fail

    async def complete(self, messages):
        for message in messages:
            assert "host-evidence" not in json.dumps(_encode_message(message))
        self.calls += 1
        if self.fail:
            raise ModelTransportError("mock")
        if self.draft_at == self.calls:
            return ModelReply(answer="Unverified discovery speculation.")
        return ModelReply(calls=(ToolCall(str(self.calls), "search_papers",
                                         json.dumps({"query": f"rotor {self.calls}", "limit": 1})),))


class Roles:
    source = "model"

    def __init__(self, verdict):
        self.verdict = verdict
        self.calls = []
        self.evidence = ()

    async def gaps(self, request, plan, evidence, sources, missing):
        self.calls.append("gap")
        return tuple(item.id for item in plan), ("q1",) if self.verdict == "conflicting" else ()

    async def synthesize(self, request, plan, evidence, sources, missing, conflicts):
        self.calls.append("synthesis")
        assert evidence and all(item.paper_id in {p.paper_id for p in sources} for item in evidence)
        self.evidence = evidence
        self.conflicts = conflicts
        return "A plausible draft must still be checked against the excerpts."

    async def verify(self, request, plan, answer, evidence, sources, missing, conflicts):
        self.calls.append("verification")
        assert evidence == self.evidence
        assert conflicts == self.conflicts
        return tuple(Claim(item.id, "The fictional rotor result.", (evidence[0].evidence_id,), self.verdict) for item in plan)


def exercise(tmp_path, *, model_limit=8, model=None, outcomes=((EARLY,), (LATE,)),
             roles=None, question=QUESTION, policy=PhasePolicy(), retries=2, configure=None, planner=None,
             chunking=Chunking()):
    settings = load_settings({"MAX_MODEL_CALLS": str(model_limit), "MAX_RESEARCH_RETRIES": str(retries)})
    provider = Papers(outcomes)
    investigator = model or Investigator()
    roles = roles or Roles("supported")
    with closing(ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic", config=chunking)) as store:
        registry = registry_for(provider, "synthetic", evidence=store)
        if configure is not None:
            configure(store, registry)
        deps = Dependencies(investigator, planner or Planner(), roles, registry,
                            store, evidence_roles=roles, phase_policy=policy)
        result = asyncio.run(run_research(question, deps, settings))
    return result, investigator, provider, roles


@pytest.mark.parametrize(("model_limit", "window", "expected_calls"), [(8, 2, 8), (12, 3, 12)])
def test_repeated_search_preserves_finalization_and_prefers_later_relevant_paper(
    tmp_path, model_limit, window, expected_calls,
):
    result, investigator, _, roles = exercise(
        tmp_path, model_limit=model_limit,
        policy=PhasePolicy(discovery_window=window, retrieval_queries_per_window=1),
    )
    assert result.report.status == "complete"
    assert result.report.usage.model_calls == expected_calls
    assert result.report.usage.tool_calls <= 12
    assert investigator.calls == (4 if model_limit == 8 else 7)
    assert roles.calls[-2:] == ["synthesis", "verification"]
    assert {item.paper_id for item in result.report.evidence} == {"fixture-late"}
    assert result.selected_count == 1 and result.candidate_count == 2
    acquisition = next(event for event in result.trace if event.node == "evidence_acquisition")
    assert acquisition.phase_detail["attempts"][0]["initiator"] == "host"
    assert acquisition.phase_detail["attempts"][0]["accepted"] == 1


def test_early_draft_does_not_bypass_retrieval(tmp_path):
    model = Investigator(draft_at=2)
    result, _, _, roles = exercise(tmp_path, outcomes=((LATE,),), model=model, retries=0)
    assert roles.calls == ["synthesis", "verification"]
    assert "Unverified discovery speculation." not in result.report.to_json()
    assert result.trace[-3].node == "synthesis"
    assert len({item.evidence_id for item in result.report.evidence}) == len(result.report.evidence)


def test_metadata_only_sources_trigger_bounded_discovery_then_abstention(tmp_path):
    result, _, _, roles = exercise(tmp_path, outcomes=((replace(LATE, abstract=None),),))
    assert roles.calls == []
    assert result.report.status == "partial" and not result.report.evidence and not result.report.findings
    assert result.report.missing_subquestions == ("q1", "q2")
    assert any(event.status == "abstained_no_evidence" for event in result.trace)


@pytest.mark.parametrize("verdict", ["conflicting", "insufficient"])
def test_unverified_claims_stay_out_of_findings_and_keep_sanitized_provenance(tmp_path, verdict):
    result, _, _, _ = exercise(tmp_path, roles=Roles(verdict))
    assert result.report.status == "partial" and result.report.evidence and not result.report.findings
    assert result.report.missing_subquestions == ("q1", "q2")
    assessments = next(event.phase_detail["claim_assessments"] for event in result.trace if event.node == "final_verification")
    assert {item["assessment"] for item in assessments} == {verdict}
    assert all(item["evidence_ids"] and "text" not in item for item in assessments)


@pytest.mark.parametrize("transport", [True, False])
def test_fatal_errors_never_continue_to_retrieval_or_finalize(tmp_path, transport):
    result, model, papers, roles = exercise(
        tmp_path, model=Investigator(fail=transport),
        outcomes=((LATE,),) if transport else (FatalAcademicError("academic_authentication_failed"),),
    )
    assert result.report.termination == ("provider_error" if transport else "academic_authentication_failed")
    assert model.calls == 1 and papers.calls == int(not transport) and roles.calls == []
    assert not any(event.node in {"evidence_acquisition", "synthesis", "final_verification"} for event in result.trace)


def test_follow_up_material_enters_full_context_without_losing_earlier_disagreement(tmp_path, monkeypatch):
    question = ResearchRequest("How did the rotor behave during thermal cycling?", max_papers=8)
    early = tuple(
        Paper(f"fixture-early-{i}", "Rotor observation", (), 2020, abstract=text)
        for i, text in enumerate((
            "Rotor accelerated during observation rotor speed increased steadily",
            "Rotor decelerated during observation rotor speed decreased steadily",
            "Rotor rotated at baseline rotor measurements recorded precisely",
            "Rotor completed trial rotation rotor signal logging continued",
        ))
    )
    late = Paper("fixture-thermal", "Thermal cycling measurements", (), 2021,
                 abstract="Thermal cycling revealed fatigue damage")

    class RotorPlanner(Planner):
        async def plan(self, request):
            return ("Describe rotor speed during observation", "Establish thermal cycling fatigue damage")

    class CoverageRoles(Roles):
        async def gaps(self, request, plan, evidence, sources, missing):
            assert len(evidence) == 8
            assert {item.paper_id for item in evidence} == {paper.paper_id for paper in early}
            self.initial = {item.evidence_id for item in evidence}
            return ("q2",), ("q1",)

        async def verify(self, request, plan, answer, evidence, sources, missing, conflicts):
            assert evidence == self.evidence and len(evidence) == 8
            assert conflicts == ("q1",)
            by_paper = {item.paper_id: item.evidence_id for item in evidence}
            assert {"fixture-early-0", "fixture-early-1", late.paper_id}.issubset(by_paper)
            omitted = self.initial - {item.evidence_id for item in evidence}
            assert len(omitted) == 1
            return (
                Claim("q1", "The earlier sources disagree about the direction of change.",
                      (by_paper["fixture-early-0"], by_paper["fixture-early-1"]), "conflicting"),
                Claim("q2", "Thermal cycling revealed fatigue damage.", (by_paper[late.paper_id],), "supported"),
                Claim("q2", "The excluded excerpt corroborates the claim.", tuple(omitted), "supported"),
            )

    def configure(store, registry):
        retrieve = store.retrieve_evidence

        def grouped(query, paper_ids, k, **scope):
            if late.paper_id in paper_ids:
                group = [late.paper_id]
            elif query == question.question:
                group = [p.paper_id for p in early[:2]]
            else:
                group = [p.paper_id for p in early[2:]]
            return retrieve(query, [key for key in group if key in paper_ids], k, **scope)

        monkeypatch.setattr(store, "retrieve_evidence", grouped)

    class TwoSearches(Investigator):
        async def complete(self, messages):
            self.calls += 1
            return ModelReply(calls=(ToolCall(str(self.calls), "search_papers",
                                         json.dumps({"query": "rotor", "limit": 4})),))

    roles = CoverageRoles("supported")
    result, _, _, _ = exercise(
        tmp_path, question=question, model=TwoSearches(), roles=roles, planner=RotorPlanner(),
        outcomes=(early, early, (late,), (late,)), configure=configure, chunking=Chunking(size=5, overlap=0),
    )
    assert result.report.status == "partial" and result.report.missing_subquestions == ("q1",)
    assert [claim.text for claim in result.report.findings] == ["Thermal cycling revealed fatigue damage."]
    assert len(result.report.evidence) == 9
    # The previous insertion slice omitted the late source in this actual graph run.
    assert {item.evidence_id for item in result.report.evidence[:8]} == roles.initial
    assert late.paper_id not in {item.paper_id for item in result.report.evidence[:8]}
    assert late.paper_id in {item.paper_id for item in roles.evidence}
    synth, final = (next(e for e in result.trace if e.node == n) for n in ("synthesis", "final_verification"))
    assert synth.phase_detail["validated_evidence_count"] == 9
    assert synth.phase_detail["selected_evidence_ids"] == final.phase_detail["selected_evidence_ids"]
    assert [row["assessment"] for row in final.phase_detail["claim_assessments"]] == [
        "conflicting", "supported", "insufficient",
    ]


def test_context_selection_is_independent_of_ledger_order(tmp_path):
    from researchpilot.research_graph import _select_evidence_context
    from researchpilot.research_report import Subquestion

    with closing(ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")) as store:
        for paper in (EARLY, LATE):
            store.ingest(paper)
        items = store.retrieve_evidence("rotor", [EARLY.paper_id, LATE.paper_id], 2).evidence
    state = {"request": QUESTION, "plan": (Subquestion("q1", "magnetic rotor"),), "missing": ("q1",), "coverage_conflicts": ()}
    assert _select_evidence_context(state, items) == _select_evidence_context(state, tuple(reversed(items)))
    assert _select_evidence_context(state, items)[0].paper_id == LATE.paper_id


@pytest.mark.parametrize("retracted", [True, False])
def test_follow_up_revalidation_removes_quarantined_or_refreshed_evidence(tmp_path, retracted):
    revised = replace(LATE, is_retracted=True) if retracted else replace(LATE, abstract="Rotor measurements were revised.")
    result, _, _, roles = exercise(tmp_path, outcomes=((LATE,), (LATE,), (revised,), (revised,)))
    acquisitions = [e for e in result.trace if e.node == "evidence_acquisition"]
    original = set(acquisitions[0].evidence_ids)
    assert original
    assert original.isdisjoint(item.evidence_id for item in result.report.evidence)
    if retracted:
        assert not roles.evidence and result.report.source_issues[0].status == "retracted"
    else:
        assert roles.evidence and all(item.excerpt == revised.abstract for item in roles.evidence)


@pytest.mark.parametrize(("error", "termination", "outcome"), [
    ("invalid_arguments", "provider_error", "argument_error"),
    ("unknown_tool", "provider_error", "contract_error"),
    ("academic_quota_unverified", "academic_quota_unverified", "fatal_academic"),
    ("tool_failure", "search_limit", "backend_error"),
    (None, "search_limit", "empty"),
])
def test_host_retrieval_outcomes_are_not_conflated(tmp_path, monkeypatch, error, termination, outcome):
    def configure(store, registry):
        execute = registry.execute

        async def controlled(call, request):
            if call.name == "retrieve_evidence":
                return ToolResult(call.call_id, error=error, retrieval=RetrievalResult("synthetic", ()) if not error else None)
            return await execute(call, request)

        monkeypatch.setattr(registry, "execute", controlled)

    result, model, papers, roles = exercise(tmp_path, outcomes=((LATE,),), configure=configure, retries=0)
    assert result.report.termination == termination and not result.report.evidence
    assert model.calls == papers.calls == 2 and not roles.calls
    host = next(e for e in result.trace if e.node == "evidence_acquisition")
    assert host.status == outcome
    assert len(host.phase_detail["attempts"]) == (1 if error else 2)
    assert ("One or more workflow operations returned errors." in result.report.limitations) == bool(error)
    if outcome not in {"empty", "backend_error"}:
        assert result.trace[-1].node == "report_composer"
        assert not any(e.node in {"evidence_gap", "synthesis", "final_verification"} for e in result.trace)


def test_snapshot_invalidation_after_synthesis_stops_without_verifier_call(tmp_path):
    class InvalidatingRoles(Roles):
        async def synthesize(self, *args):
            text = await super().synthesize(*args)
            self.store.ingest(replace(LATE, abstract="The source changed after synthesis."))
            return text

    roles = InvalidatingRoles("supported")

    def configure(store, registry):
        roles.store = store

    result, _, _, _ = exercise(tmp_path, outcomes=((LATE,),), roles=roles, configure=configure, retries=0)
    assert roles.calls == ["synthesis"]
    assert result.report.termination == "provider_error" and result.report.usage.model_calls == 4
    assert not result.report.evidence and not result.report.findings
    assert any(e.status == "snapshot_invalidated" for e in result.trace)
