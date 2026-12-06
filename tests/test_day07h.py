"""Version 1 offline discovery comparison using fictional methods and records."""

import asyncio
import json
import os
from contextlib import closing
from pathlib import Path
from time import monotonic

import httpx
import pytest

from researchpilot.cache import PaperCache
from researchpilot.discovery_policy import research_intent
from researchpilot.openalex import OpenAlexProvider


@pytest.mark.parametrize(("strategy", "expected"), [
    ("broad", "from_publication_date:1900-01-01,to_publication_date:2010-12-31"),
    ("title", "title.search:prism indexing,from_publication_date:1900-01-01,to_publication_date:2010-12-31"),
    ("title_abstract", "title_and_abstract.search:prism indexing,from_publication_date:1900-01-01,to_publication_date:2010-12-31"),
])
def test_discovery_filters_are_bounded_mock_only_and_cache_isolated(tmp_path, strategy, expected):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"results": [work(1, "prism indexing", "Short abstract.", 1999)]})

    async def run():
        cache = PaperCache(tmp_path / "cache.sqlite3", 60)
        async with OpenAlexProvider.offline_discovery(httpx.MockTransport(handler), strategy, cache=cache) as provider:
            first = await provider.search_papers("prism indexing", 1900, 2010, 1)
            assert first == await provider.search_papers("prism indexing", 1900, 2010, 1)
            if strategy != "broad":
                with pytest.raises(ValueError, match="field-search"):
                    await provider.search_papers("prism,from_publication_date:1999")
        if strategy != "broad":
            async with OpenAlexProvider.offline_discovery(httpx.MockTransport(handler), "broad", cache=cache) as provider:
                assert await provider.search_papers("prism indexing", 1900, 2010, 1)

    asyncio.run(run())
    assert len(calls) == (1 if strategy == "broad" else 2)
    first = calls[0].url
    assert first.host == "api.openalex.org" and first.path == "/works"
    assert first.params["filter"] == expected and first.params["page"] == "1"
    assert first.params.get("search") == ("prism indexing" if strategy == "broad" else None)


def test_intent_is_bounded_and_question_is_the_only_required_origin_objective():
    auxiliary = ("Find later applications", "Reconstruct the formula", "Count the citations")
    question = "Which original paper introduced prism indexing?"
    intent = research_intent(question, auxiliary)
    assert (intent.kind, intent.core, intent.auxiliary) == ("original_publication", (question,), auxiliary)
    comparison = research_intent("Compare prism indexing and beam indexing", auxiliary)
    assert comparison.kind == "method_comparison" and comparison.auxiliary == ("Count the citations",)
    assert research_intent("Summarize literature about indexing", auxiliary).kind == "literature_synthesis"


def work(key, title, abstract, year, citations=0, doi=None):
    index = {}
    for i, word in enumerate((abstract or "").split()):
        index.setdefault(word, []).append(i)
    return {
        "id": f"https://openalex.org/W{key}", "title": title, "publication_year": year, "doi": doi,
        "authorships": [{"author": {"display_name": "Fictional Researcher"}}],
        "abstract_inverted_index": index, "is_retracted": False, "cited_by_count": citations,
    }


PRIMARY = work(99, "Prism indexing", "We introduce prism indexing. A prism redirects a record.", 1985)
EARLIEST = work(21, "Prism indexing terminology", "A note mentions prism indexing in passing.", 1977)
GENERATED = work(22, "Prism indexing", "We introduce prism indexing. Automatically generated summary.", 2026,
                 doi="10.5281/zenodo.555")
LATER = tuple(work(n, "Prism indexing applications",
                   "We apply prism indexing. Prism indexing supports analysis of beam images and prism indexing catalogs.",
                   2018 + n, citations=50_000 + n) for n in range(1, 6))
ORIGIN = "Which original paper introduced prism indexing?"


async def graph_case(tmp_path, windows, *, revised, question=ORIGIN, max_papers=3, strategy="broad",
                     references=(), plan=None, minilm=False, preserve_rank=False, pages_per_window=2, request_years=(None, None)):
    pytest.importorskip("langgraph")
    pytest.importorskip("chromadb")
    pytest.importorskip("mcp")
    from researchpilot.config import load_settings
    from researchpilot.embeddings import FakeEmbedding, MiniLMEmbedding
    from researchpilot.mcp_integration.contracts import registry_for
    from researchpilot.research_graph import Dependencies, run_research
    from researchpilot.model_research import ModelAssessor
    from researchpilot.retrieval import ChromaEvidenceStore
    from researchpilot.schemas import ModelReply, ResearchRequest, ToolCall

    plan = plan or ("Identify the original prism indexing publication", "Find later prism indexing applications",
                    "Reconstruct the formula", "Trace citations")
    http_requests = []
    queries = []
    retrieval_ms = []

    def upstream(request):
        http_requests.append(request.url.path)
        assert request.url.path == "/works"
        rows = windows[min((len(http_requests) - 1) // pages_per_window, len(windows) - 1)]
        return httpx.Response(200, json={"results": rows, "meta": {"count": len(rows)}})

    class Planner:
        uses_model = True

        async def plan(self, request):
            return plan

    class Model:
        async def complete(self, messages):
            queries.append(f"prism indexing {len(queries) + 1}")
            return ModelReply(calls=(ToolCall(str(len(queries)), "search_papers",
                                             json.dumps({"query": queries[-1], "limit": 10})),))

    class Roles:
        source = "model"

        async def gaps(self, request, plan, evidence, sources, missing):
            return missing, ()

        async def synthesize(self, request, plan, evidence, sources, missing, conflicts):
            assert request.question == question
            self.snapshot = evidence
            return "Scripted draft for the controlled comparison."

    class ScriptedAssessment:
        async def structured(self, instructions, context, name, schema):
            assert name == "research_assessment" and context["question"] == question
            assert tuple(e["evidence_id"] for e in context["evidence"]) == tuple(e.evidence_id for e in roles.snapshot)
            if revised:
                assert context["required_question_id"] == context["objectives"][-1]["id"]
                assert context["objectives"][-1]["objective"] == question
                assert "every material requirement" in instructions and "regardless of voice" in instructions
                assert all("source_kind_signal" in source for source in context["sources_metadata"])
            else:
                assert "required_question_id" not in context and "regardless of voice" not in instructions
            claims = []
            for objective, (paper_id, label, *verdict) in zip(context["objectives"], references):
                item = next((e for e in context["evidence"] if e["paper_id"] == paper_id), None)
                if item is not None:
                    claims.append(dict(subquestion_id=objective["id"], text=label,
                                       evidence_ids=[item["evidence_id"]], assessment=verdict[0] if verdict else "supported"))
            return json.dumps({"claims": claims})

    class MeasuredStore(ChromaEvidenceStore):
        def retrieve_evidence(self, *args, **kwargs):
            started = monotonic()
            try:
                return super().retrieve_evidence(*args, **kwargs)
            finally:
                retrieval_ms.append((monotonic() - started) * 1000)

    embedding = MiniLMEmbedding(Path(os.environ["RESEARCHPILOT_TEST_MINILM_CACHE"])) if minilm else FakeEmbedding()
    async with OpenAlexProvider.offline_discovery(httpx.MockTransport(upstream), strategy) as provider:
        with closing(MeasuredStore(tmp_path, embedding, "academic")) as store:
            registry = registry_for(provider, "academic", evidence=store)
            roles = Roles()
            settings = load_settings({"MAX_MODEL_CALLS": "12", "MAX_TOOL_CALLS": "12", "MAX_RESEARCH_RETRIES": "2"})
            deps = Dependencies(Model(), Planner(), ModelAssessor(ScriptedAssessment()), registry, store, evidence_roles=roles,
                                scientific_discovery=revised, discovery_search_strategy=provider.search_strategy,
                                preserve_provider_rank=preserve_rank)
            run = await run_research(ResearchRequest(question, *request_years, max_papers=max_papers), deps, settings)
    assert len(http_requests) == len(run.report.search_history) <= 7
    assert run.report.usage.model_calls <= 12 and run.report.usage.tool_calls <= 12
    return run, len(http_requests), sum(retrieval_ms)


def selected_ids(run):
    return {pid for e in run.trace if e.node == "candidate_selection" for pid in e.phase_detail["eligible_paper_ids"]}


def comparison_metrics(run, searches, retrieval_ms, expected):
    candidates = {row["paper_id"] for e in run.trace if e.node == "candidate_selection"
                  for row in e.phase_detail["candidates"]}
    positions = [eid for e in run.trace if e.node == "evidence_acquisition"
                 for a in e.phase_detail["attempts"] for eid in a["retrieved_evidence_ids"]]
    findings = {c.text for c in run.report.findings}
    return dict(
        primary_candidate_recall=int("openalex:W99" in candidates),
        primary_selection_recall=int("openalex:W99" in selected_ids(run)),
        core_coverage=int(bool(findings & expected)), unique_evidence=len(run.report.evidence),
        repeated_positions=len(positions) - len(set(positions)), returned_positions=len(positions),
        searches=searches, tools=run.report.usage.tool_calls, models=run.report.usage.model_calls,
        supported=len(findings), accurate=len(findings & expected),
        abstained=not findings, retrieval_ms=round(retrieval_ms, 2),
    )


def test_version_1_constructed_comparison_and_late_admission(tmp_path, capsys):
    # A–E and G: original competes with popular applications, a mention, and a generated record.
    label = "The fictional prism indexing paper introduced prism indexing."
    windows = (LATER[:4], (LATER[4], EARLIEST), (PRIMARY, GENERATED))
    metrics = {}
    for revised in (False, True):
        run, searches, elapsed = asyncio.run(graph_case(
            tmp_path / str(revised), windows, revised=revised,
            references=(("openalex:W99", label),),
        ))
        key = "revised" if revised else "frozen"
        metrics[key] = comparison_metrics(run, searches, elapsed, {label})
        assert len(run.report.plan) == (1 if revised else 4)
        assert metrics[key]["primary_candidate_recall"] == 1
    assert metrics["frozen"]["primary_selection_recall"] == 0 and metrics["frozen"]["abstained"]
    assert metrics["revised"]["primary_selection_recall"] == 1 and metrics["revised"]["accurate"] == 1
    with capsys.disabled():
        print("\nDAY07H_COMPARISON_V1 " + json.dumps(metrics, sort_keys=True))


def test_unchanged_source_revision_skips_duplicate_retrieval(tmp_path):
    run, _, _ = asyncio.run(graph_case(tmp_path, ((LATER[0],),), revised=True))
    acquisition = [e.phase_detail for e in run.trace if e.node == "evidence_acquisition"]
    assert len({e["corpus_revision"] for e in acquisition}) == 1
    assert sum(len(e["attempts"]) for e in acquisition) == 1
    assert sum(len(e["skips"]) for e in acquisition) >= 1
    assert run.report.status == "partial" and not run.report.findings


def test_focused_core_query_recovers_missed_excerpt(tmp_path, capsys):
    # F: the question's topic is spread through four high-scoring distractors.
    terms = ["prism beam survey records indexing"] * 5
    noise = tuple(work(n, "Prism beam survey", terms[n - 1], 2000 + n) for n in range(1, 5))
    marker = work(99, "Spectral register", "Spectral register calibrated detector wavelengths.", 1985)
    question = "Summarize prism beam survey records indexing"
    plan = ("Spectral register calibrated detector wavelengths", "Prism beam survey records indexing")
    label = "The spectral register calibrated detector wavelengths."
    metrics = {}
    for revised in (False, True):
        run, searches, elapsed = asyncio.run(graph_case(
            tmp_path / str(revised), ((marker, *noise),), revised=revised, question=question, max_papers=5, plan=plan,
            references=(("openalex:W99", label),),
        ))
        key = "revised" if revised else "frozen"
        metrics[key] = comparison_metrics(run, searches, elapsed, {label})
        if revised:
            assert any(a["query"] == plan[0] for e in run.trace if e.node == "evidence_acquisition"
                       for a in e.phase_detail["attempts"])
    assert metrics["frozen"]["core_coverage"] == 0 and metrics["revised"]["core_coverage"] == 1
    with capsys.disabled():
        print("\nDAY07H_COMPARISON_FOCUSED_V1 " + json.dumps(metrics, sort_keys=True))


@pytest.mark.parametrize("row", [EARLIEST, GENERATED, LATER[0], work(99, "Prism indexing", None, 1985)])
def test_semantic_verifier_abstains_on_misleading_or_unavailable_evidence(tmp_path, row):
    key = "openalex:" + row["id"].rsplit("/", 1)[-1]
    run, _, _ = asyncio.run(graph_case(tmp_path, ((row,),), revised=True,
                                      references=((key, "Unsupported priority assertion", "insufficient"),)))
    assert run.report.status == "partial" and not run.report.findings
    assert run.report.missing_subquestions == ("q1",)


def test_revised_graph_with_pinned_pretrained_minilm_when_requested(tmp_path):
    if not os.environ.get("RESEARCHPILOT_TEST_MINILM_CACHE"):
        # Hosted CI still executes the complete integration with FakeEmbedding.
        embedding = False
    else:
        embedding = True
    run, _, _ = asyncio.run(graph_case(tmp_path, ((PRIMARY,),), revised=True, strategy="title", minilm=embedding,
                                      references=(("openalex:W99", "We introduce prism indexing."),)))
    assert run.report.status == "complete" and len(run.report.findings) == 1
    assert any(e.phase_detail["search"]["strategy"] == "title" for e in run.trace if e.node == "tool_execution")


def test_changed_indexed_content_allows_same_retrieval_again(tmp_path):
    update = work(99, "Prism indexing", "We introduce prism indexing. Updated fictional mechanism.", 1985)
    run, _, _ = asyncio.run(graph_case(tmp_path, ((PRIMARY,), (update,)), revised=True,
                                      references=(("openalex:W99", "The update is retained."),)))
    acquisition = [e.phase_detail for e in run.trace if e.node == "evidence_acquisition"]
    assert len({e["corpus_revision"] for e in acquisition}) == 2
    attempts = [a for e in acquisition for a in e["attempts"]]
    assert len(attempts) == 2 and attempts[0]["query_id"] == attempts[1]["query_id"]
    assert attempts[0]["retrieved_evidence_ids"] != attempts[1]["retrieved_evidence_ids"]
    assert all("Updated" in e.excerpt for e in run.report.evidence)


def test_negative_fixture_comparison_retains_abstention(tmp_path, capsys):
    metadata = work(99, "Prism indexing", None, 1985)
    metrics = {}
    for revised in (False, True):
        run, searches, elapsed = asyncio.run(graph_case(
            tmp_path / str(revised), ((metadata, *LATER[:2]),), revised=revised,
        ))
        metrics["revised" if revised else "frozen"] = comparison_metrics(run, searches, elapsed, set())
        assert run.report.status == "partial" and not run.report.findings
        assert "openalex:W99" not in selected_ids(run)
    with capsys.disabled():
        print("\nDAY07H_COMPARISON_ABSTENTION_V1 " + json.dumps(metrics, sort_keys=True))


def test_comparison_keeps_both_method_objectives_in_scope(tmp_path):
    question = "Compare reflective prism indexing versus acoustic beam indexing."
    plan = ("Reflective prism routing", "Acoustic beam routing", "Count the citations")
    prism = work(71, "Reflective prism routing", "Reflective prism routing uses a lens.", 1985)
    beam = work(72, "Acoustic beam routing", "Acoustic beam routing uses an emitter.", 1986)
    run, _, _ = asyncio.run(graph_case(
        tmp_path, ((prism, beam, *LATER[:2]),), revised=True, question=question, plan=plan,
        references=(("openalex:W71", "Prism uses a lens."), ("openalex:W72", "Beam uses an emitter."),
                    ("openalex:W72", "Prism uses a lens while beam uses an emitter.")),
    ))
    assert run.report.status == "complete"
    assert tuple(o.objective for o in run.report.plan) == (*plan[:2], question)
    assert run.trace[0].phase_detail["auxiliary"] == ("Count the citations",)
    assert {e.paper_id for e in run.report.evidence} >= {"openalex:W71", "openalex:W72"}
    assert run.trace[0].phase_detail["intent"] == "method_comparison"


@pytest.mark.parametrize(("question", "plan", "secondary_kept"), [
    ("Compare prism indexing and beam indexing, including citation counts.",
     ("Compare prism indexing and beam indexing", "Count the citations"), True),
    ("Which original paper introduced prism indexing, and what is the method formula?",
     ("Find the original prism indexing paper", "State the formula"), True),
    ("Which original paper introduced prism indexing and what is its citation history?",
     ("Find the original prism indexing paper", "Trace citation history"), True),
    ("Compare prism indexing and beam indexing by scholarly impact.",
     ("Compare prism indexing and beam indexing", "Count the citations"), True),
    ("Compare prism indexing and beam indexing, and provide the publication venue for each.",
     ("Describe prism indexing", "Describe beam indexing"), False),
])
def test_full_user_requirements_survive_classification_and_planner_omission(tmp_path, question, plan, secondary_kept):
    run, _, _ = asyncio.run(graph_case(
        tmp_path, ((PRIMARY,),), revised=True, question=question, plan=plan,
        references=(("openalex:W99", "This covers only the first planner objective."),
                    ("openalex:W99", "Full secondary evidence is unavailable.", "insufficient")),
    ))
    assert tuple(o.objective for o in run.report.plan) == (*plan, question)
    assert run.trace[0].phase_detail["auxiliary"] == ()
    assert run.report.status == "partial" and run.report.missing_subquestions == ("q2", "q3")
    assert len(run.report.findings) == 1
    if not secondary_kept:
        assert "publication venue for each" in run.report.plan[-1].objective


@pytest.mark.parametrize(("abstract", "supported"), [
    ("We introduce prism indexing in this paper.", True),
    ("The authors first presented prism indexing in this paper.", True),
    ("Prism indexing was first described in this paper.", True),
    ("We introduce adaptive prism indexing, a modification of the existing prism indexing method.", False),
    ("This report mentions prism indexing when describing another topic.", False),
    ("Automatically generated note. We introduce prism indexing; source and priority are unverified.", False),
    ("Prism indexing appears in these notes. Its attribution is unclear.", False),
])
def test_origin_assessment_uses_claim_semantics_across_contribution_wording(tmp_path, abstract, supported):
    row = work(99, "Prism indexing", abstract, 1985)
    run, _, _ = asyncio.run(graph_case(
        tmp_path, ((row,),), revised=True,
        references=(("openalex:W99", "This work first introduced the fictional prism indexing method.",
                     "supported" if supported else "insufficient"),),
    ))
    assert len(run.report.findings) == int(supported)
    decision = next(e for e in run.trace if e.node == "final_verification")
    if supported:
        assert run.report.status == "complete" and decision.status == "supported"
        ranking = next(e.phase_detail["candidates"][0]["signals"] for e in run.trace if e.node == "candidate_selection")
        assert ranking["contribution"] == abstract.startswith("We introduce")
    else:
        assert run.report.status == "partial" and decision.status == "abstained_on_gaps"


def test_explicit_secondary_requirement_can_complete_with_full_support(tmp_path):
    question = "Compare prism indexing and beam indexing, including citation counts."
    plan = ("Compare prism indexing and beam indexing", "Count the citations")
    row = work(99, "Prism and beam indexing",
               "Prism uses a lens; beam uses an emitter. Prism has five citations and beam has seven.", 1985)
    run, _, _ = asyncio.run(graph_case(
        tmp_path, ((row,),), revised=True, question=question, plan=plan,
        references=(("openalex:W99", "Prism uses a lens and beam uses an emitter."),
                    ("openalex:W99", "Prism has five citations and beam has seven."),
                    ("openalex:W99", "Prism uses a lens and has five citations; beam uses an emitter and has seven.")),
    ))
    assert tuple(o.objective for o in run.report.plan) == (*plan, question)
    assert run.report.status == "complete" and not run.report.missing_subquestions


TOP = work(91, "Prism indexing", "A prism redirects the record in prism indexing.", 2001)
LOCAL = work(92, "Prism indexing", "We introduce prism indexing for catalog searches.", 2019)
OTHER = work(93, "Prism indexing", "Prism indexing combines catalog results.", 2020)
UNRELATED = work(94, "Ocean tides", "A tide gauge measures water level.", 2010)


def selections(run):
    assert run.report.termination != "provider_error"
    return [event.phase_detail for event in run.trace if event.node == "candidate_selection"]


def decision(window, key):
    return next(row for row in window["candidates"] if row["paper_id"] == f"openalex:W{key}")


def test_provider_position_protects_relevant_source_without_supporting_priority(tmp_path):
    pages = ((TOP, LOCAL, OTHER),)
    reference = ("openalex:W91", "The selected paper was the first to introduce prism indexing.", "insufficient")
    old, *_ = asyncio.run(graph_case(tmp_path / "old", pages, revised=True))
    new, *_ = asyncio.run(graph_case(tmp_path / "new", pages, revised=True, preserve_rank=True, references=(reference,)))
    old_first, new_first = selections(old)[0], selections(new)[0]
    assert old_first["eligible_paper_ids"] == ("openalex:W92",)
    assert new_first["eligible_paper_ids"] == ("openalex:W91",)
    protected = decision(new_first, 91)
    assert protected["provider_rank_protected"] and protected["decision"] == "indexed"
    position = protected["search_position"]
    assert position["normalized_tool_position"] == 1 and position["dispatch"] == 1
    assert position["strategy"] == "broad" and len(position["query_sha256"]) == 64
    assert (position["year_from"], position["year_to"]) == (1000, 2100)
    assert any(event.node == "evidence_acquisition" and event.evidence_ids for event in new.trace)
    assert any(item.paper_id == "openalex:W91" for item in new.report.evidence)
    assert not new.report.findings and new.report.status == "partial"


@pytest.mark.parametrize("first", [
    UNRELATED,
    work(94, "Prism indexing", None, 2010),
    TOP | {"id": "https://openalex.org/W94", "is_retracted": True},
    TOP | {"id": "https://openalex.org/W94", "publication_year": 2200},
])
def test_protection_does_not_bypass_topic_abstract_or_scope(tmp_path, first):
    run, *_ = asyncio.run(graph_case(tmp_path, ((first, TOP, LOCAL),), revised=True, preserve_rank=True))
    window = selections(run)[0]
    assert window["eligible_paper_ids"] == ("openalex:W91",)
    assert decision(window, 91)["search_position"]["normalized_tool_position"] == 2
    assert all(not row.get("provider_rank_protected") for row in window["candidates"]
               if row["paper_id"] == "openalex:W94")
    assert all(item.paper_id != "openalex:W94" or first is UNRELATED for item in run.report.evidence)


def test_cross_query_ties_and_duplicates_preserve_earliest_best_position(tmp_path):
    pages = ((UNRELATED, TOP, LOCAL), (OTHER, TOP, LOCAL), (TOP, OTHER, LOCAL))
    run, *_ = asyncio.run(graph_case(
        tmp_path, pages, revised=True, preserve_rank=True, pages_per_window=1,
    ))
    first, later, *_ = selections(run)
    assert first["eligible_paper_ids"] == ("openalex:W93",)
    assert decision(first, 91)["search_position"]["dispatch"] == 1
    assert decision(first, 91)["search_position"]["normalized_tool_position"] == 2
    assert later["eligible_paper_ids"] == ("openalex:W93", "openalex:W91")
    assert decision(later, 91)["provider_rank_protected"]
    assert decision(later, 91)["search_position"]["normalized_tool_position"] == 1
    assert run.selected_count == 3 and run.candidate_count == 4
    assert any(item.paper_id == "openalex:W91" for item in run.report.evidence)


def test_retraction_quarantine_keeps_consumed_slot_and_blocks_return(tmp_path):
    pages = ((TOP, LOCAL, OTHER), (TOP | {"is_retracted": True}, LOCAL, OTHER), (TOP, LOCAL, OTHER))
    run, *_ = asyncio.run(graph_case(tmp_path, pages, revised=True, preserve_rank=True))
    first, second, last = selections(run)
    assert decision(first, 91)["provider_rank_protected"]
    assert "openalex:W91" not in second["eligible_paper_ids"] and "openalex:W91" not in last["eligible_paper_ids"]
    assert last["index_slots_consumed"] == run.selected_count == 3
    assert len(last["eligible_paper_ids"]) == 2
    assert all(item.paper_id != "openalex:W91" for item in run.report.evidence)


def test_one_slot_stays_consumed_when_new_high_ranked_source_arrives(tmp_path):
    run, *_ = asyncio.run(graph_case(
        tmp_path, ((LOCAL,), (TOP,)), revised=True, preserve_rank=True, max_papers=1,
    ))
    windows = selections(run)
    assert len(windows) >= 2
    assert windows[0]["eligible_paper_ids"] == windows[-1]["eligible_paper_ids"] == ("openalex:W92",)
    assert decision(windows[-1], 91)["decision"] == "selection_or_time_limit"
    assert not decision(windows[-1], 91)["provider_rank_protected"]
    assert run.selected_count == 1


def test_no_eligible_protection_falls_back_to_day07h(tmp_path):
    noise = tuple(work(key, "Ocean tides", "A tide gauge measures water level.", 2010) for key in (94, 95, 96))
    run, *_ = asyncio.run(graph_case(
        tmp_path, ((*noise, LOCAL),), revised=True, preserve_rank=True, max_papers=4,
    ))
    first = selections(run)[0]
    assert first["eligible_paper_ids"][0] == "openalex:W92"
    assert decision(first, 92)["search_position"]["normalized_tool_position"] == 4
    assert not any(row.get("provider_rank_protected") for row in first["candidates"])
