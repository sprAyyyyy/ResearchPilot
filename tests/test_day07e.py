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
from researchpilot.embeddings import FakeEmbedding  # noqa: E402
from researchpilot.mcp_integration.contracts import registry_for  # noqa: E402
from researchpilot.providers import ModelTransportError, _encode_message  # noqa: E402
from researchpilot.research_graph import Dependencies, PhasePolicy, run_research  # noqa: E402
from researchpilot.research_report import Claim  # noqa: E402
from researchpilot.retrieval import ChromaEvidenceStore  # noqa: E402
from researchpilot.schemas import FatalAcademicError, ModelReply, Paper, ResearchRequest, ToolCall  # noqa: E402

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
             roles=None, question=QUESTION, policy=PhasePolicy(), retries=2):
    settings = load_settings({"MAX_MODEL_CALLS": str(model_limit), "MAX_RESEARCH_RETRIES": str(retries)})
    provider = Papers(outcomes)
    investigator = model or Investigator()
    roles = roles or Roles("supported")
    with closing(ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")) as store:
        deps = Dependencies(investigator, Planner(), roles, registry_for(provider, "synthetic", evidence=store),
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
