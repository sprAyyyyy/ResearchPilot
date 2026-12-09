"""Ownership barriers and the supported cross-thread writer reproduction."""

import asyncio
import json
from contextlib import closing
from dataclasses import replace
from threading import Event, Thread

import httpx
import pytest

pytest.importorskip("langgraph")
pytest.importorskip("chromadb")
pytest.importorskip("mcp")

from researchpilot import research_graph as graph  # noqa: E402
from researchpilot.providers import OpenAIProvider  # noqa: E402
from researchpilot.research_demo import ScriptedPlanner  # noqa: E402
from researchpilot.tools import RETRIEVE_NAME, SEARCH_NAME, ToolRegistry  # noqa: E402
from tests.test_day08a import PAPERS, REQUEST, SETTINGS, Assessor, Roles, call_reply, draft_reply  # noqa: E402
from tests.test_day08b import arguments, fixture  # noqa: E402

WAIT = 8


def wait(event):
    assert event.wait(WAIT), "Timed out at the ownership barrier"


async def research(store, registry, respond, *, reuse=False, roles=None):
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
        model = OpenAIProvider(client, "fixture-model", "fixture-key", tool_registry=registry)
        return await graph.run_research(
            REQUEST, graph.Dependencies(
                model, ScriptedPlanner(), Assessor(), registry, store, evidence_roles=roles or Roles(),
                phase_policy=graph.PhasePolicy(discovery_window=3),
            ), SETTINGS, _offline_retrieval_reuse=reuse,
        )


def test_ordinary_writer_after_final_acceptance(tmp_path, monkeypatch):
    store, registry, _ = fixture(tmp_path)
    at_acceptance = Event()
    writer_done = Event()
    changed = replace(PAPERS[0], abstract="The revised fictional archive ranks lanterns by weight.")
    writer_calls = []
    writer_errors = []
    messages = []

    async def search(_):
        return (changed,)

    ordinary = ToolRegistry(fixture_search=search, evidence=store)

    def writer_response(_):
        writer_calls.append(1)
        if len(writer_calls) == 1:
            return call_reply(SEARCH_NAME, '{"query":"lantern","limit":1}', 1)
        return draft_reply()

    def writer():
        try:
            wait(at_acceptance)
            asyncio.run(research(store, ordinary, writer_response))
        except Exception as exc:
            writer_errors.append(exc)
        finally:
            writer_done.set()

    accept = graph.RetrievalReuse.accept

    def interleave(self, *args):
        accepted = accept(self, *args)
        if accepted:
            at_acceptance.set()
            wait(writer_done)
        return accepted

    monkeypatch.setattr(graph.RetrievalReuse, "accept", interleave)

    def respond(request):
        messages.append(json.loads(request.content)["messages"])
        ordinal = len(messages)
        if ordinal == 1:
            return call_reply(SEARCH_NAME, '{"query":"lantern","limit":9}', ordinal)
        if ordinal in (3, 4):
            return call_reply(RETRIEVE_NAME, arguments(), ordinal)
        return draft_reply()

    thread = Thread(target=writer, daemon=True)
    with closing(store):
        thread.start()
        try:
            run = asyncio.run(research(store, registry, respond, reuse=True))
        finally:
            at_acceptance.set()
            thread.join(WAIT)
        assert not thread.is_alive() and len(messages) >= 5
        observation = next(message for message in messages[4] if message.get("tool_call_id") == "call-4")
        excerpt = json.loads(observation["content"])["retrieval"]["evidence"][0]["excerpt"]
        with store._transaction() as db:
            source, _ = store._load(db, PAPERS[0].paper_id)
        assert excerpt == source.text, (excerpt, source.text)
        assert not writer_calls and len(writer_errors) == 1
        assert "ownership" in str(writer_errors[0]).lower()
        assert any(item.excerpt == excerpt and store.validate_evidence(item) for item in run.report.evidence)
        reuse_events = [event.phase_detail["retrieval"] for event in run.trace
                        if (event.phase_detail or {}).get("retrieval", {}).get("reused")]
        assert len(reuse_events) == 1 and reuse_events[0]["new"] == 0 and reuse_events[0]["repeated"] == 1


@pytest.mark.parametrize(("first_reuse", "second_reuse", "conflict"), [
    (False, True, True), (True, True, True), (False, False, False),
])
def test_ownership_admission_and_normal_release(tmp_path, first_reuse, second_reuse, conflict):
    store, offline, writes = fixture(tmp_path)
    ordinary = ToolRegistry(fixture_search=None, evidence=store)

    async def scenario():
        entered = asyncio.Event()
        resume = asyncio.Event()
        calls = []

        async def paused(_):
            entered.set()
            await asyncio.wait_for(resume.wait(), WAIT)
            return draft_reply()

        def respond(_):
            calls.append(1)
            return draft_reply()

        first = asyncio.create_task(research(store, offline if first_reuse else ordinary, paused, reuse=first_reuse))
        try:
            await asyncio.wait_for(entered.wait(), WAIT)
            second = research(store, offline if second_reuse else ordinary, respond, reuse=second_reuse)
            if conflict:
                with pytest.raises(ValueError, match="index ownership"):
                    await asyncio.wait_for(second, WAIT)
                assert not calls and not writes
            else:
                await asyncio.wait_for(second, WAIT)
                assert calls
        finally:
            resume.set()
            await asyncio.wait_for(first, WAIT)
        before = len(calls)
        await asyncio.wait_for(research(store, offline, respond, reuse=True), WAIT)
        assert len(calls) > before

    with closing(store):
        asyncio.run(scenario())


def test_equivalent_paths_and_independent_directories(tmp_path):
    from researchpilot.embeddings import FakeEmbedding
    from researchpilot.offline_retrieval import synthetic_index_ownership
    from researchpilot.retrieval import ChromaEvidenceStore

    path = tmp_path / "index"
    first, _, _ = fixture(path)
    alias = tmp_path / "alias"
    alias.symlink_to(path, target_is_directory=True)
    with (closing(first),
          closing(ChromaEvidenceStore(alias / ".." / "alias", FakeEmbedding(), "synthetic")) as second,
          closing(ChromaEvidenceStore(tmp_path / "independent", FakeEmbedding(), "synthetic")) as independent):
        with synthetic_index_ownership(first, exclusive=True):
            with pytest.raises(ValueError, match="index ownership"):
                with synthetic_index_ownership(second, exclusive=False):
                    pytest.fail("An alias bypassed the exclusive lease")
            with synthetic_index_ownership(independent, exclusive=True):
                pass


def test_exception_releases_ownership(tmp_path):
    from researchpilot.offline_retrieval import synthetic_index_ownership

    store, _, _ = fixture(tmp_path)
    with closing(store):
        with pytest.raises(RuntimeError, match="fixture exception"):
            with synthetic_index_ownership(store, exclusive=False):
                raise RuntimeError("fixture exception")
        with synthetic_index_ownership(store, exclusive=True):
            pass


def test_cancellation_retains_ownership_until_native_writer_finishes(tmp_path, monkeypatch):
    from importlib import import_module

    workers = import_module("researchpilot.local_work")
    store, offline, _ = fixture(tmp_path)
    writing = Event()
    finish = Event()
    released = Event()
    post_cancel_calls = []

    async def search(_):
        return (PAPERS[0],)

    ordinary = ToolRegistry(fixture_search=search, evidence=store)
    ingest = store.ingest

    def paused_ingest(paper):
        writing.set()
        wait(finish)
        return ingest(paper)

    monkeypatch.setattr(store, "ingest", paused_ingest)
    finished = workers._OwnedWork.finished

    def observe_completion(self, future):
        finished(self, future)
        if self.closed:
            released.set()

    monkeypatch.setattr(workers._OwnedWork, "finished", observe_completion)

    ordinary_calls = 0

    def ordinary_response(_):
        nonlocal ordinary_calls
        ordinary_calls += 1
        if ordinary_calls == 1:
            return call_reply(SEARCH_NAME, '{"query":"lantern","limit":1}', 1)
        return draft_reply()

    def exclusive_response(_):
        post_cancel_calls.append(1)
        return draft_reply()

    async def scenario():
        running = asyncio.create_task(research(store, ordinary, ordinary_response))
        try:
            await asyncio.to_thread(wait, writing)
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(running, WAIT)
            with pytest.raises(ValueError, match="index ownership"):
                await asyncio.wait_for(research(store, offline, exclusive_response, reuse=True), WAIT)
            assert post_cancel_calls == []
            with store._transaction() as db:
                assert store._load(db, PAPERS[0].paper_id) is None
        finally:
            finish.set()
        await asyncio.to_thread(wait, released)
        with store._transaction() as db:
            assert store._load(db, PAPERS[0].paper_id) is not None
        await asyncio.wait_for(research(store, offline, exclusive_response, reuse=True), WAIT)
        assert post_cancel_calls

    with closing(store):
        asyncio.run(scenario())
