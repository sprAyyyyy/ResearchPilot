import asyncio
import hashlib
import json
import math
import socket
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from researchpilot.academic import normalize_work
from researchpilot.agent import run_agent
from researchpilot.config import load_settings
from researchpilot.documents import Chunking, chunk_document, ingest_abstract
from researchpilot.embeddings import (
    MINILM_MODEL, MINILM_REVISION, FakeEmbedding, MiniLMEmbedding, checked_vectors,
)
from researchpilot.openalex import OpenAlexProvider
from researchpilot.providers import _encode_message
from researchpilot.rag_demo import SYNTHETIC_PAPERS
from researchpilot.retrieval import ChromaEvidenceStore
from researchpilot.schemas import ModelReply, ResearchRequest, ToolCall
from researchpilot.tools import RETRIEVE_NAME, ToolRegistry


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("Offline test attempted to use the network")

    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)


def work():
    return {
        "id": "https://openalex.org/W123",
        "doi": "https://doi.org/10.1234/AbC",
        "primary_location": {"landing_page_url": "https://example.org/article", "license": "cc-by"},
        "abstract_inverted_index": {"A": [0, 3], "replayed": [1], "abstract.": [2]},
    }


STAMP = "2026-12-04T00:00:00+00:00"


def test_abstract_contract():
    paper = normalize_work(work(), STAMP)
    assert paper is not None
    source = ingest_abstract(paper, "academic")
    assert source is not None
    assert (source.paper_id, source.doi, source.provider) == ("openalex:W123", "10.1234/abc", "openalex")
    assert (source.source_url, source.section) == ("https://example.org/article", "abstract")
    assert (source.access_level, source.retrieved_at, source.license) == ("abstract", STAMP, None)
    assert source.text == "A replayed abstract. A"
    assert source.content_sha256 == hashlib.sha256(source.text.encode()).hexdigest()
    licensed = replace(paper, license="CC BY 4.0")
    assert ingest_abstract(licensed, "academic").license == "CC BY 4.0"
    assert "license" not in paper.as_observation()
    assert licensed.as_observation()["license"] == licensed.license
    assert ingest_abstract(replace(paper, fetched_at=None), "academic").document_id == source.document_id
    assert ingest_abstract(replace(paper, abstract=source.text + " "), "academic").document_id != source.document_id


@pytest.mark.parametrize("abstract", [None, "", " \t\n"])
def test_missing_abstract(abstract):
    paper = normalize_work(work(), STAMP)
    assert ingest_abstract(replace(paper, abstract=abstract), "academic") is None
    assert ingest_abstract(replace(paper, access_level="metadata"), "academic") is None
    assert ingest_abstract(replace(SYNTHETIC_PAPERS[0], abstract=abstract), "synthetic") is None


def test_ingestion_rejects_wrong_corpus_or_id():
    paper = normalize_work(work(), STAMP)
    for candidate, corpus in (
        (paper, "synthetic"), (SYNTHETIC_PAPERS[0], "academic"),
        (replace(paper, openalex_id="https://openalex.org/W999"), "academic"),
        (replace(SYNTHETIC_PAPERS[0], paper_id="openalex:W123"), "synthetic"),
    ):
        with pytest.raises(ValueError):
            ingest_abstract(candidate, corpus)


@pytest.mark.parametrize("text", [" word ", "  café 🙂\t重复, café 🙂\t重复!  ", ("same same. " * 240) + "last"])
def test_chunk_boundaries(text):
    embedder = FakeEmbedding()
    paper = replace(SYNTHETIC_PAPERS[0], abstract=text)
    source = ingest_abstract(paper, "synthetic")
    config = Chunking(6, 2)
    chunks = chunk_document(source, embedder.offsets, config, 4)
    assert chunks == chunk_document(source, embedder.offsets, config, 4)
    assert chunks[0].start == 0 and chunks[-1].end == len(text)
    assert len({chunk.chunk_id for chunk in chunks}) == len(chunks)
    for chunk in chunks:
        assert text[chunk.start:chunk.end] == chunk.excerpt
        assert hashlib.sha256(chunk.excerpt.encode()).hexdigest() == chunk.content_sha256
        assert 0 < len(embedder.offsets(chunk.excerpt)) <= 4
    for left, right in zip(chunks, chunks[1:]):
        assert right.start > left.start and right.end > left.end
        assert len(embedder.offsets(text[right.start:left.end])) == 2
    other = chunk_document(source, embedder.offsets, Chunking(6, 1), 4)
    assert chunks[0].chunk_id != other[0].chunk_id


def test_empty_source_chunking():
    embedder = FakeEmbedding()
    source = ingest_abstract(SYNTHETIC_PAPERS[0], "synthetic")
    assert chunk_document(replace(source, text=""), embedder.offsets, Chunking(), 254) == ()
    with pytest.raises(ValueError):
        chunk_document(source, embedder.offsets, Chunking(180, 30), 30)


@pytest.mark.parametrize("vectors", [[[1, 0, 0]], [[math.nan, 0]], [[math.inf, 0]], [[0, 0]], [[True, 0]], []])
def test_invalid_embeddings(vectors):
    with pytest.raises(ValueError):
        checked_vectors(vectors, 1, 2)


def test_fake_embedding():
    fake = FakeEmbedding()
    rows = fake.embed(["Café! compass", "compass café!"])
    assert rows[0] == rows[1] == FakeEmbedding().embed(["Café! compass"])[0]
    assert checked_vectors(rows, 2, fake.identity.dimension) == rows
    assert fake.embed([]) == []
    with pytest.raises(ValueError):
        fake.embed(["\n \t"])


def test_minilm_adapter_contract(monkeypatch, tmp_path):
    class FakeTokenizer:
        is_fast = True
        model_max_length = 512

        def num_special_tokens_to_add(self, *, pair):
            assert not pair
            return 2

        def __call__(self, text, **kwargs):
            assert kwargs == {
                "add_special_tokens": False, "return_offsets_mapping": True,
                "truncation": False, "verbose": False,
            }
            return {"offset_mapping": FakeEmbedding().offsets(text)}

    class FakeSentenceTransformer:
        tokenizer = FakeTokenizer()
        max_seq_length = 256

        def __init__(self, name, **kwargs):
            assert name == MINILM_MODEL
            assert kwargs == {
                "revision": MINILM_REVISION, "device": "cpu", "cache_folder": str(tmp_path),
                "local_files_only": True, "trust_remote_code": False,
                "model_kwargs": {"use_safetensors": True},
            }

        def get_sentence_embedding_dimension(self):
            return 384

        def encode(self, texts, *, normalize_embeddings, show_progress_bar):
            assert texts == ["Café"]
            assert normalize_embeddings and not show_progress_bar
            return [[1.0] + [0.0] * 383]

    monkeypatch.setitem(sys.modules, "sentence_transformers",
                        SimpleNamespace(SentenceTransformer=FakeSentenceTransformer))
    adapter = MiniLMEmbedding(tmp_path)
    assert adapter.embed([]) == []
    assert len(adapter.embed(["Café"])[0]) == 384
    assert adapter.offsets("Café!") == [(0, 4), (4, 5)]
    for invalid in ("  ", "word " * 255):
        with pytest.raises(ValueError):
            adapter.embed([invalid])


def test_minilm_actual_library_fails_with_empty_cache(monkeypatch, tmp_path):
    pytest.importorskip("sentence_transformers")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    with pytest.raises(OSError):
        MiniLMEmbedding(tmp_path)


def test_actual_sentence_transformers_encode_with_generated_local_weights(tmp_path):
    pytest.importorskip("sentence_transformers")
    import torch
    from transformers import BertConfig, BertModel, BertTokenizerFast

    # Generate small test-only weights. This exercises the loader without the published model.
    snapshot = tmp_path / "models--sentence-transformers--all-MiniLM-L6-v2" / "snapshots" / MINILM_REVISION
    pooling = snapshot / "1_Pooling"
    pooling.mkdir(parents=True)
    vocab = snapshot / "vocab.txt"
    vocab.write_text("[PAD]\n[UNK]\n[CLS]\n[SEP]\n[MASK]\nlocal\ntest\n")
    BertTokenizerFast(vocab_file=str(vocab), model_max_length=512).save_pretrained(snapshot)
    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(123)
        BertModel(BertConfig(
            vocab_size=7, hidden_size=384, num_hidden_layers=1, intermediate_size=128,
        )).save_pretrained(snapshot, safe_serialization=True)
    (snapshot / "sentence_bert_config.json").write_text('{"max_seq_length": 256}')
    (snapshot / "modules.json").write_text(json.dumps([
        {"idx": 0, "name": "0", "path": "", "type": "sentence_transformers.models.Transformer"},
        {"idx": 1, "name": "1", "path": "1_Pooling", "type": "sentence_transformers.models.Pooling"},
    ]))
    (pooling / "config.json").write_text('{"word_embedding_dimension": 384, "pooling_mode_mean_tokens": true}')

    adapter = MiniLMEmbedding(tmp_path)
    assert adapter.offsets("local test") == [(0, 5), (6, 10)]
    vector, = adapter.embed(["local test"])
    assert len(vector) == 384
    assert math.hypot(*vector) == pytest.approx(1.0)


@pytest.fixture
def store(tmp_path):
    pytest.importorskip("chromadb")
    return ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")


def test_persistence_and_idempotent_ingestion(store, tmp_path):
    paper = SYNTHETIC_PAPERS[0]
    chunks = store.ingest(paper)
    assert chunks == store.ingest(paper)
    assert store._collection.count() == len(chunks) == 1
    before = store.retrieve_evidence("compass", [paper.paper_id], 5)
    reopened = ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")
    after = reopened.retrieve_evidence("compass", [paper.paper_id], 5)
    assert before == after
    assert reopened.validate_evidence(after.evidence[0])
    assert after.evidence[0].excerpt == paper.abstract
    assert ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic", Chunking(60, 10)).collection_name != (
        reopened.collection_name
    )


def test_change_prunes_stale_chunks(store):
    paper = SYNTHETIC_PAPERS[0]
    initial = store.ingest(paper)[0]
    old = store.retrieve_evidence("compass", [paper.paper_id], 5).evidence[0]
    new_paper = replace(paper, abstract="A replacement sunset note.")
    current = store.ingest(new_paper)[0]
    assert current.chunk_id != initial.chunk_id
    assert store._collection.get()["ids"] == [current.chunk_id]
    assert not store.validate_evidence(old)
    assert store.retrieve_evidence("sunset", [paper.paper_id], 5).evidence[0].excerpt == new_paper.abstract
    assert store.ingest(replace(new_paper, abstract=None)) == ()
    assert store._collection.count() == 0
    assert store.retrieve_evidence("sunset", [paper.paper_id], 5).evidence == ()


def test_partial_ingestion_preserves_active_revision(monkeypatch, store):
    paper = SYNTHETIC_PAPERS[0]
    old_id = store.ingest(paper)[0].chunk_id
    new_paper = replace(paper, abstract="replacement " * 500)
    original = store._collection.upsert
    calls = 0

    def fail_after_first(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("Injected batch failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(store, "_batch_size", 1)
    monkeypatch.setattr(store._collection, "upsert", fail_after_first)
    with pytest.raises(RuntimeError, match="Injected"):
        store.ingest(new_paper)
    assert store._collection.count() == 2
    assert store.retrieve_evidence("replacement", [paper.paper_id], 5).evidence[0].chunk_id == old_id
    chunks = store.ingest(new_paper)
    assert store._collection.count() == len(chunks)
    assert old_id not in store._collection.get()["ids"]


def test_failed_prune_keeps_old_chunks_invisible_and_retry_recovers(monkeypatch, store):
    paper = SYNTHETIC_PAPERS[0]
    store.ingest(paper)
    old = store.retrieve_evidence("compass", [paper.paper_id], 1).evidence[0]
    replacement = replace(paper, abstract="The new version describes a lighthouse.")

    def fail_delete(*args, **kwargs):
        raise RuntimeError("Injected prune failure")

    with monkeypatch.context() as patch:
        patch.setattr(store._collection, "delete", fail_delete)
        with pytest.raises(RuntimeError, match="Injected prune failure"):
            store.ingest(replacement)

    assert store._collection.count() == 2
    assert not store.validate_evidence(old)
    current, = store.retrieve_evidence("compass", [paper.paper_id], 5).evidence
    assert current.excerpt == replacement.abstract
    assert store.validate_evidence(current)

    chunks = store.ingest(replacement)
    assert store._collection.get()["ids"] == [chunk.chunk_id for chunk in chunks]


def test_empty_filter_and_top_k(store):
    compass = SYNTHETIC_PAPERS[0].paper_id
    assert store.retrieve_evidence("compass", [compass], 5).evidence == ()
    paper_ids = [paper.paper_id for paper in SYNTHETIC_PAPERS]
    for paper in SYNTHETIC_PAPERS:
        store.ingest(paper)
    assert len(store.retrieve_evidence("compass", paper_ids, 2).evidence) == 2
    subset = store.retrieve_evidence("compass", ["fixture-train"], 5).evidence
    assert [item.paper_id for item in subset] == ["fixture-train"]
    with pytest.raises(ValueError, match="not indexed"):
        store.retrieve_evidence("compass", ["fixture-unknown"], 5)


@pytest.mark.parametrize("field,value", [
    ("evidence_id", "forged"), ("chunk_id", "forged"), ("paper_id", "fixture-unknown"),
    ("document_id", "forged"), ("excerpt", "invented"), ("source_url", "https://example.org"),
    ("section", "methods"), ("start", -1), ("end", 1000), ("content_sha256", "forged"),
    ("source_sha256", "forged"), ("access_level", "abstract"), ("corpus", "academic"),
    ("license", "CC0"), ("provider", "openalex"), ("rank", 0), ("score", float("nan")),
])
def test_evidence_tampering(store, field, value):
    paper = SYNTHETIC_PAPERS[0]
    store.ingest(paper)
    evidence = store.retrieve_evidence("compass", [paper.paper_id], 1).evidence[0]
    assert store.validate_evidence(evidence)
    assert not store.validate_evidence(replace(evidence, **{field: value}))


def test_store_rejects_source_manifest_corruption(store, tmp_path):
    paper = SYNTHETIC_PAPERS[0]
    store.ingest(paper)
    with closing(sqlite3.connect(tmp_path / "sources.sqlite3")) as db, db:
        raw = json.loads(db.execute("SELECT source FROM sources").fetchone()[0])
        db.execute("UPDATE sources SET source = ?", (json.dumps(raw | {"text": "corrupt"}),))
    with pytest.raises(ValueError, match="provenance"):
        store.retrieve_evidence("compass", [paper.paper_id], 1)


def test_openalex_to_evidence_and_corpus_isolation(store, tmp_path):
    async def lookup():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(
            200, json=work(),
        ))) as client:
            return await OpenAlexProvider(client).get_paper("W123")

    paper = asyncio.run(lookup())
    academic = ChromaEvidenceStore(tmp_path, FakeEmbedding(), "academic")
    with pytest.raises(ValueError):
        academic.ingest(SYNTHETIC_PAPERS[0])
    with pytest.raises(ValueError):
        store.ingest(paper)
    academic.ingest(paper)
    evidence = academic.retrieve_evidence("replayed", [paper.paper_id], 5).evidence[0]
    assert (evidence.excerpt, evidence.corpus, evidence.access_level) == (paper.abstract, "academic", "abstract")
    assert evidence.source_url == paper.source_url
    assert academic.validate_evidence(evidence)
    assert not store.validate_evidence(evidence)
    with pytest.raises(ValueError):
        academic.retrieve_evidence("compass", ["fixture-compass"], 5)
    assert RETRIEVE_NAME not in ToolRegistry.for_academic(SimpleNamespace())
    with pytest.raises(ValueError):
        ToolRegistry.for_academic(SimpleNamespace(), store)
    names = {spec["function"]["name"] for spec in ToolRegistry.for_academic(SimpleNamespace(), academic).specifications}
    assert names == {"search_papers", "get_paper", RETRIEVE_NAME}


@pytest.mark.parametrize("arguments", [
    {"k": True}, {"k": 11}, {"query": "x" * 501}, {"paper_ids": []},
    {"paper_ids": "fixture-compass"}, {"paper_ids": ["fixture-compass"] * 2},
    {"paper_ids": ["openalex:W123"]}, {"paper_ids": ["fixture-compass", "fixture-kite"]},
    {"corpus": "academic"},
])
def test_registry_validates_arguments(arguments):
    class Backend:
        corpus = "synthetic"

        def retrieve_evidence(self, query, paper_ids, k):
            pytest.fail("Rejected arguments reached the backend")

    registry = ToolRegistry(evidence=Backend())
    args = {"query": "compass", "paper_ids": ["fixture-compass"], "k": 1} | arguments
    result = asyncio.run(registry.execute(
        ToolCall("test", RETRIEVE_NAME, json.dumps(args)), ResearchRequest("compass", max_papers=1),
    ))
    assert result.error == "invalid_arguments"
    assert result.retrieval is None


def test_registry_tool_agent_and_serialization(store):
    store.ingest(SYNTHETIC_PAPERS[0])

    class ScriptedModel:
        tool_registry = ToolRegistry(evidence=store)

        async def complete(self, messages):
            if len(messages) == 1:
                return ModelReply(calls=(ToolCall("fixture-evidence", RETRIEVE_NAME, json.dumps(
                    {"query": "compass", "paper_ids": ["fixture-compass"], "k": 1},
                )),))
            observation = messages[-1]
            tool_message = _encode_message(observation)
            assert tool_message["tool_call_id"] == "fixture-evidence"
            content = json.loads(tool_message["content"])
            assert content["source"] == "synthetic_fixture"
            assert content["retrieval"]["evidence"][0]["paper_id"] == "fixture-compass"
            assert store.validate_evidence(observation.retrieval.evidence[0])
            return ModelReply(answer="One synthetic source span was retrieved.")

    result = asyncio.run(run_agent(ResearchRequest("compass"), ScriptedModel(), load_settings({})))
    assert (result.status, result.model_calls, result.tool_calls) == ("complete", 2, 1)
    assert "tool 1: ok (1 evidence spans)" in result.trace
    assert RETRIEVE_NAME not in ToolRegistry()


def test_collection_identity_tracks_embedding_identity(store, tmp_path):
    original = FakeEmbedding()

    for kwargs in ({"revision": "2"}, {"dimension": 16}, {"model": "different-model"}):
        embedding = FakeEmbedding()
        embedding.identity = replace(original.identity, **kwargs)
        assert ChromaEvidenceStore(tmp_path, embedding, "synthetic").collection_name != store.collection_name


def test_registry_charges_failed_evidence_attempt_to_budget():
    class Backend:
        corpus = "synthetic"

        def retrieve_evidence(self, query, paper_ids, k):
            raise AssertionError("Rejected arguments should never reach the backend")

    class ScriptedModel:
        tool_registry = ToolRegistry(evidence=Backend())

        async def complete(self, messages):
            return ModelReply(calls=(
                ToolCall("invalid", RETRIEVE_NAME, "{}"),
                ToolCall("second", RETRIEVE_NAME, "{}"),
            ))

    caps = replace(load_settings({}), max_tool_calls=1)
    result = asyncio.run(run_agent(ResearchRequest("compass"), ScriptedModel(), caps))
    assert (result.status, result.model_calls, result.tool_calls) == ("tool_limit", 1, 1)
    assert "tool 1: invalid_arguments" in result.trace


def test_registry_deadline_does_not_accept_late_evidence():
    from threading import Event

    from researchpilot.retrieval import RetrievalResult

    release = Event()

    class Backend:
        corpus = "synthetic"

        def retrieve_evidence(self, query, paper_ids, k):
            release.wait(timeout=5)
            return RetrievalResult("synthetic", ())

    class ScriptedModel:
        tool_registry = ToolRegistry(evidence=Backend())

        async def complete(self, messages):
            return ModelReply(calls=(ToolCall("slow", RETRIEVE_NAME, json.dumps(
                {"query": "compass", "paper_ids": ["fixture-compass"], "k": 1},
            )),))

    async def run():
        try:
            caps = replace(load_settings({}), run_timeout_seconds=1)
            return await run_agent(ResearchRequest("compass"), ScriptedModel(), caps)
        finally:
            release.set()

    result = asyncio.run(run())
    assert (result.status, result.model_calls, result.tool_calls) == ("deadline", 1, 1)
    assert not any("evidence spans" in entry for entry in result.trace)


@pytest.mark.parametrize(("year_from", "year_to", "expected"), [
    (2020, 2022, {"fixture-in", "fixture-upper"}),
    (None, 2021, {"fixture-before", "fixture-in"}),
    (2021, None, {"fixture-in", "fixture-upper", "fixture-after"}),
    (None, None, {"fixture-before", "fixture-in", "fixture-upper", "fixture-after", "fixture-unknown"}),
])
def test_evidence_registry_inherits_year_bounds_and_excludes_retractions(store, year_from, year_to, expected):
    base = SYNTHETIC_PAPERS[0]
    papers = [
        replace(base, paper_id=f"fixture-{name}", year=year, is_retracted=retracted)
        for name, year, retracted in (
            ("before", 2019, False), ("in", 2021, False), ("upper", 2022, None),
            ("after", 2024, False), ("unknown", None, None), ("retracted", 2021, True),
        )
    ]
    for paper in papers:
        store.ingest(paper)
    registry = ToolRegistry(evidence=store)
    result = asyncio.run(registry.execute(
        ToolCall("scope", RETRIEVE_NAME, json.dumps({
            "query": "compass", "paper_ids": [paper.paper_id for paper in papers], "k": 10,
        })),
        ResearchRequest("Find evidence", year_from=year_from, year_to=year_to, max_papers=6),
    ))
    assert result.error is None
    items = result.retrieval.evidence
    assert {item.paper_id for item in items} == expected
    provenance = {paper.paper_id: (paper.year, paper.is_retracted) for paper in papers}
    for item in items:
        assert (item.year, item.is_retracted) == provenance[item.paper_id]
        assert store.validate_evidence(item)


def test_metadata_refresh_invalidates_prior_evidence(store):
    paper = replace(SYNTHETIC_PAPERS[0], year=2020, is_retracted=False)
    store.ingest(paper)
    old, = store.retrieve_evidence("compass", [paper.paper_id], 1).evidence
    assert not store.validate_evidence(replace(old, year=2022))
    assert not store.validate_evidence(replace(old, is_retracted=None))
    store.ingest(replace(paper, is_retracted=True))
    assert not store.validate_evidence(old)
    assert store.retrieve_evidence("compass", [paper.paper_id], 1).evidence == ()


def test_legacy_manifest_requires_explicit_rebuild(store, tmp_path):
    with closing(sqlite3.connect(tmp_path / "sources.sqlite3")) as db:
        db.execute("PRAGMA user_version = 0")
    with pytest.raises(ValueError, match="fresh index directory"):
        ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")


def test_retrieval_accepts_maximum_escaped_unicode_query_and_canonical_ids():
    from researchpilot.retrieval import RetrievalResult

    query = "😀" * 500
    paper_ids = [f"fixture-{index:02d}" + "a" * 98 for index in range(20)]
    escaped_ids = ",".join('"' + "".join(f"\\u{ord(char):04x}" for char in value) + '"' for value in paper_ids)
    raw = '{"query":' + json.dumps(query) + ',"paper_ids":[' + escaped_ids + '],"k":10}'
    assert len(raw) > 18000

    class Backend:
        corpus = "synthetic"

        def retrieve_evidence(self, actual_query, actual_ids, actual_k):
            assert (actual_query, actual_ids, actual_k) == (query, paper_ids, 10)
            return RetrievalResult("synthetic", ())

    result = asyncio.run(ToolRegistry(evidence=Backend()).execute(
        ToolCall("unicode", RETRIEVE_NAME, raw), ResearchRequest("Find evidence", max_papers=20),
    ))
    assert result.error is None


@pytest.mark.parametrize("raw", [
    " " * 22001 + "{}",
    '{"query":"ok","paper_ids":["fixture-compass"],"k":1',
    '{"query":"ok","query":"duplicate","paper_ids":["fixture-compass"],"k":1}',
    '{"query":"ok","paper_ids":["fixture-compass"],"k":1,"year_from":2020}',
    r'{"query":"\ud800","paper_ids":["fixture-compass"],"k":1}',
])
def test_retrieval_rejects_invalid_serialized_arguments(raw):
    class Backend:
        corpus = "synthetic"

        def retrieve_evidence(self, query, paper_ids, k):
            pytest.fail("Invalid arguments reached the backend")

    result = asyncio.run(ToolRegistry(evidence=Backend()).execute(
        ToolCall("invalid", RETRIEVE_NAME, raw), ResearchRequest("Find evidence"),
    ))
    assert result.error == "invalid_arguments"
