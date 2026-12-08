"""Independent review reproductions for the offline retrieval cache."""

import asyncio
from contextlib import closing
from dataclasses import replace

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("chromadb")
pytest.importorskip("mcp")

from researchpilot import research_graph as graph  # noqa: E402
from researchpilot.tools import SEARCH_NAME  # noqa: E402
from tests.test_day08a import PAPERS  # noqa: E402
from tests.test_day08b import IDS, arguments, context_for, fixture, initial_state, step  # noqa: E402


def prepare(tmp_path):
    store, registry, calls = fixture(tmp_path)
    for paper in PAPERS[:2]:
        store.ingest(paper)
    return store, context_for(store, registry), calls


def test_source_changes_after_lookup(tmp_path, monkeypatch):
    store, context, _ = prepare(tmp_path)
    state = initial_state()
    local = graph.local_work

    async def run():
        raw = arguments(ids=IDS)
        await step(context, state, raw)
        state["evidence"] = ()

        async def mutate(fn, *args, **kwargs):
            result = await local(fn, *args, **kwargs)
            if fn == context.retrieval_reuse.lookup and result[1] is not None:
                store.ingest(replace(PAPERS[1], abstract="Updated fictional source."))
            return result

        monkeypatch.setattr(graph, "local_work", mutate)
        result = await step(context, state, raw)
        detail = state["trace"][-1].phase_detail["retrieval"]
        assert not detail["reused"] and detail["new"] == 0
        assert result.retrieval is None and state["evidence"] == ()

    with closing(store):
        asyncio.run(run())


def vector_update(store, item, vector):
    store._collection.update(ids=[item.chunk_id], embeddings=[vector])


def test_vector_only_update(tmp_path):
    store, context, calls = prepare(tmp_path)
    state = initial_state()
    query = PAPERS[0].abstract
    args = arguments(query=query, k=1)

    async def run():
        first = (await step(context, state, args)).retrieval.evidence[0]
        assert first.score == pytest.approx(1)
        revision = store.corpus_revision(IDS)
        vector_update(store, first, [-value for value in store._embed([query])[0]])
        assert store.corpus_revision(IDS) == revision
        fresh = store.retrieve_evidence(query, IDS[:1], 1).evidence[0]
        assert fresh.score == pytest.approx(-1)
        second = (await step(context, state, args)).retrieval.evidence[0]
        assert second == fresh and len(calls) == 3

    with closing(store):
        asyncio.run(run())


def test_search_limit_observation(tmp_path):
    store, context, _ = prepare(tmp_path)

    async def run():
        state = initial_state()
        await step(context, state, '{"query":"lantern","limit":1}', SEARCH_NAME)
        detail = state["trace"][-1].phase_detail["discovery"]
        assert [o["decision"] for o in detail["observations"]] == ["admitted"]
        assert [detail[k] for k in (
            "input_count", "evaluated_count", "admitted_count", "rejected_count", "unexamined_count",
        )] == [9, 1, 1, 0, 8]

    with closing(store):
        asyncio.run(run())


def test_non_top_k_vector_changes_ranking(tmp_path):
    store, context, calls = prepare(tmp_path)
    state = initial_state()
    query = PAPERS[0].abstract
    args = arguments(query=query, ids=IDS, k=1)

    async def run():
        query_vector = store._embed([query])[0]
        with store._transaction() as db:
            keys = [next(iter(store._load(db, paper_id)[1])) for paper_id in IDS]
        store._collection.update(ids=keys, embeddings=[store._embed(["The archive"])[0], [-v for v in query_vector]])
        first = (await step(context, state, args)).retrieval.evidence[0]
        assert first.paper_id == IDS[0]
        store._collection.update(ids=keys[1:], embeddings=[query_vector])
        second = (await step(context, state, args)).retrieval.evidence[0]
        assert second.paper_id == IDS[1] and len(calls) == 2

    with closing(store):
        asyncio.run(run())


def test_index_changes_between_retrieval_and_publication(tmp_path, monkeypatch):
    store, context, calls = prepare(tmp_path)
    state = initial_state()
    acquire = context.dependencies.registry.acquire
    args = arguments(query=PAPERS[0].abstract)

    async def mutate(*args):
        result, captured = await acquire(*args)
        assert captured
        if len(calls) == 1:
            item = result.retrieval.evidence[0]
            vector_update(store, item, [-v for v in store._embed([PAPERS[0].abstract])[0]])
        return result, captured

    async def run():
        monkeypatch.setattr(context.dependencies.registry, "acquire", mutate)
        first = await step(context, state, args)
        assert first.retrieval.evidence[0].score == pytest.approx(1)
        assert not context.retrieval_reuse.results
        second = await step(context, state, args)
        assert second.retrieval.evidence[0].score == pytest.approx(-1)
        assert len(calls) == 2

    with closing(store):
        asyncio.run(run())


def test_incomplete_vector_inspection_dispatches_normally(tmp_path, monkeypatch):
    store, context, calls = prepare(tmp_path)
    state = initial_state()
    get = store._collection.get

    def incomplete(*args, **kwargs):
        if "embeddings" in kwargs.get("include", ()):
            return {"ids": [], "embeddings": [], "metadatas": []}
        return get(*args, **kwargs)

    async def run():
        await step(context, state)
        monkeypatch.setattr(type(store._collection), "get", lambda self, *args, **kwargs: incomplete(*args, **kwargs))
        result = await step(context, state)
        assert result.retrieval is not None and len(calls) == 2
        assert not state["trace"][-1].phase_detail["retrieval"]["reused"]

    with closing(store):
        asyncio.run(run())


def test_deadline_truncates_observation(tmp_path, monkeypatch):
    store, context, _ = prepare(tmp_path)
    state = initial_state()

    async def run():
        ingest = graph.ingest_abstract

        def expire(*args):
            result = ingest(*args)
            context.budget.expires_at = 0
            return result

        monkeypatch.setattr(graph, "ingest_abstract", expire)
        await step(context, state, '{"query":"lantern","limit":9}', SEARCH_NAME)
        detail = state["trace"][-1].phase_detail["discovery"]
        assert [detail[key] for key in ("evaluated_count", "admitted_count", "rejected_count", "unexamined_count")] == [
            1, 1, 0, 8,
        ]

    with closing(store):
        asyncio.run(run())


def test_deadline_during_acceptance_validation(tmp_path, monkeypatch):
    store, context, calls = prepare(tmp_path)
    state = initial_state()
    accept = context.retrieval_reuse.accept

    def expire(*args):
        accepted = accept(*args)
        assert accepted
        context.budget.expires_at = 0
        return accepted

    async def run():
        await step(context, state)
        monkeypatch.setattr(context.retrieval_reuse, "accept", expire)
        await step(context, state)
        assert len(calls) == 1 and len(state["observations"]) == 1
        assert state["termination"] == "deadline" and context.budget.tool_calls == 2

    with closing(store):
        asyncio.run(run())


def test_cancellation_during_acceptance_validation(tmp_path, monkeypatch):
    store, context, calls = prepare(tmp_path)
    state = initial_state()
    accept = context.retrieval_reuse.accept

    def cancel(*args):
        accepted = accept(*args)
        assert accepted
        asyncio.current_task().cancel()
        return accepted

    async def run():
        await step(context, state)
        monkeypatch.setattr(context.retrieval_reuse, "accept", cancel)
        task = asyncio.create_task(step(context, state))
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(calls) == 1 and len(state["observations"]) == 1
        assert context.budget.tool_calls == 2

    with closing(store):
        asyncio.run(run())


def test_store_ownership_excludes_competing_fixture_registry(tmp_path):
    store, context, _ = prepare(tmp_path)
    registry = context.dependencies.registry
    other = type(registry)(fixture_search=None, evidence=store)
    with closing(store):
        with registry.own_store(), pytest.raises(ValueError, match="exclusively owned"):
            with other.own_store():
                pytest.fail("Competing fixture ownership was granted")
        with other.own_store():
            pass
