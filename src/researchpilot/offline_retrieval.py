"""Run-local retrieval reuse for the fictional abstract graph."""

import hashlib
import json
import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from threading import Lock
from time import perf_counter

from .embeddings import FakeEmbedding
from .local_work import owned_index_work
from .retrieval import ChromaEvidenceStore, evidence_in_scope
from .schemas import ResearchRequest
from .tools import ToolRegistry


_owned_stores: dict[Path, int] = {}
_ownership_lock = Lock()


class IndexOwnershipConflict(ValueError):
    """The requested graph run conflicts with a live index owner."""


@contextmanager
def synthetic_index_ownership(store, *, exclusive):
    """Track every supported synthetic graph writer for a canonical index directory."""
    if not isinstance(store, ChromaEvidenceStore) or store.corpus != "synthetic":
        yield
        return
    directory = store._db_path.parent.resolve()
    with _ownership_lock:
        owners = _owned_stores.get(directory, 0)
        if owners < 0 or (owners and exclusive):
            raise IndexOwnershipConflict("Conflicting synthetic index ownership")
        _owned_stores[directory] = -1 if exclusive else owners + 1

    def release():
        with _ownership_lock:
            current = _owned_stores[directory]
            if exclusive or current == 1:
                del _owned_stores[directory]
            else:
                _owned_stores[directory] = current - 1

    with owned_index_work(release):
        yield


class OfflineRetrievalRegistry(ToolRegistry):
    """Bind the normal fixture retrieval contract to the graph's own revision source."""

    def __init__(self, *, fixture_search, evidence):
        if evidence.corpus != "synthetic" or evidence.full_text_enabled:
            raise ValueError("Offline retrieval requires fictional abstracts")
        self.evidence_store = evidence
        self._capture = ContextVar("offline_retrieval_capture", default=None)
        super().__init__(fixture_search=fixture_search, evidence=self)

    def own_store(self):
        return synthetic_index_ownership(self.evidence_store, exclusive=True)

    @property
    def corpus(self):
        return self.evidence_store.corpus

    def retrieve_evidence(self, *args, **kwargs):
        capture = self._capture.get()
        if capture is None:
            return self.evidence_store.retrieve_evidence(*args, **kwargs)
        cache, identity, acquired = capture
        before = cache.snapshot(self.evidence_store, identity)
        result = self.evidence_store.retrieve_evidence(*args, **kwargs)
        if before == identity.index and cache.snapshot(self.evidence_store, identity) == before:
            acquired.append(before)
        return result

    async def acquire(self, call, request, cache, identity):
        acquired = []
        token = self._capture.set((cache, identity, acquired))
        try:
            result = await self.execute(call, request)
        finally:
            self._capture.reset(token)
        return result, bool(acquired)


@dataclass(frozen=True, slots=True)
class RetrievalIdentity:
    query: str
    paper_ids: tuple[str, ...]
    k: int
    request: ResearchRequest
    corpus: str
    backend_id: int
    eligible: tuple[str, ...]
    index: str | None


def _index_fingerprint(store, eligible, requested, request):
    """Read only the active vector records of the owned fictional Chroma index."""
    if (
        type(store) is not ChromaEvidenceStore or store.full_text_enabled or store.corpus != "synthetic"
        or type(store._embedding) is not FakeEmbedding
    ):
        return None
    collection = store._collection
    digest = hashlib.sha256()

    def bind(value):
        digest.update(json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode())
        digest.update(b"\n")

    identity = store._embedding.identity
    bind((store.collection_name, str(collection.id), collection.metadata, collection.configuration_json,
          asdict(identity), type(store._embedding).__module__, type(store._embedding).__qualname__,
          store.corpus_revision(eligible)))
    with store._transaction() as db:
        expected = {}
        for paper_id in requested:
            source, chunks = store._load(db, paper_id)
            if evidence_in_scope(source.year, source.is_retracted, request.year_from, request.year_to):
                for key, chunk in chunks.items():
                    expected[key] = {
                        "paper_id": paper_id, "chunk_id": key, "document_id": chunk.document_id,
                        "content_sha256": chunk.content_sha256, "start": chunk.start, "end": chunk.end,
                    }
        # Bound the inspection independently of collection size.
        if not expected or len(expected) > 128:
            return None
        records = collection.get(ids=sorted(expected), include=["embeddings", "metadatas"])
        vectors = records["embeddings"]
        ids = records["ids"]
        if len(ids) != len(expected) or set(ids) != expected.keys() or vectors is None:
            return None
        rows = sorted(zip(ids, vectors, records["metadatas"], strict=True), key=lambda row: row[0])
        for key, vector, metadata in rows:
            values = [float(value) for value in vector]
            if metadata != expected[key] or len(values) != identity.dimension or not all(map(math.isfinite, values)):
                return None
            bind((key, metadata, values))
    return digest.hexdigest()


class RetrievalReuse:
    def __init__(self, limit):
        self.limit = limit
        self.results = {}
        self.inspections = 0
        self.inspection_ms = 0.0
        self.validations = 0
        self.validation_ms = 0.0

    def snapshot(self, store, identity):
        started = perf_counter()
        try:
            return _index_fingerprint(store, identity.eligible, identity.paper_ids, identity.request)
        except Exception:
            return None
        finally:
            self.inspections += 1
            self.inspection_ms += (perf_counter() - started) * 1000

    def _valid(self, store, state, cached, validate):
        started = perf_counter()
        try:
            return validate(state, store, cached.retrieval.evidence) == cached.retrieval.evidence
        except Exception:
            return False
        finally:
            self.validations += 1
            self.validation_ms += (perf_counter() - started) * 1000

    def lookup(self, store, state, args, eligible, call_id, validate):
        identity = RetrievalIdentity(args.query, tuple(args.paper_ids), args.k, state["request"], store.corpus,
                                     id(store), eligible, None)
        identity = replace(identity, index=self.snapshot(store, identity))
        cached = self.results.get(identity)
        if cached is not None:
            if self._valid(store, state, cached, validate) and self.snapshot(store, identity) == identity.index:
                return identity, replace(cached, call_id=call_id)
            self.results.pop(identity)
        return identity if identity.index is not None else None, None

    def accept(self, store, state, identity, cached, eligible, validate):
        # Called inline by the graph after its final await on a cache hit.
        return (eligible == identity.eligible and self.snapshot(store, identity) == identity.index
                and self._valid(store, state, cached, validate))

    def remember(self, store, identity, result):
        if len(self.results) < self.limit and self.snapshot(store, identity) == identity.index:
            self.results[identity] = result

    def measurements(self):
        return {"index_inspections": self.inspections, "index_inspection_ms": round(self.inspection_ms, 3),
                "cache_validations": self.validations, "cache_validation_ms": round(self.validation_ms, 3)}


def evidence_novelty(proposed, validated, accepted, ledger):
    accepted_ids = {item.evidence_id for item in accepted}
    prior_ids = None if ledger is None else {item.evidence_id for item in ledger}
    new = None if prior_ids is None else accepted_ids - prior_ids
    repeated = None if prior_ids is None else accepted_ids & prior_ids
    return {
        "proposed": proposed, "validated": len(validated), "accepted": len(accepted_ids),
        "new": None if new is None else len(new),
        "repeated": None if repeated is None else len(repeated),
        "new_evidence_ids": None if new is None else tuple(sorted(new)),
        "repeated_evidence_ids": None if repeated is None else tuple(sorted(repeated)),
        "rejected": proposed - len(accepted),
    }
