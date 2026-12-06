"""Local dense retrieval with an authoritative source manifest."""

import json
import math
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from .documents import (
    Access, Chunking, Corpus, DocumentChunk, SourceDocument, chunk_document,
    ingest_abstract, make_chunk, sha256, stable_id, validate_paper_id,
)
from .embeddings import EmbeddingProvider, checked_vectors
from .schemas import Paper, validate_filters, validate_text

MAX_K = 10
MAX_PAPER_IDS = 20
MAX_QUERY_LENGTH = 500
MANIFEST_VERSION = 2


@dataclass(frozen=True, slots=True)
class Evidence:
    evidence_id: str
    chunk_id: str
    document_id: str
    paper_id: str
    excerpt: str
    source_url: str | None
    section: str
    start: int
    end: int
    content_sha256: str
    source_sha256: str
    access_level: Access
    provider: str
    corpus: Corpus
    doi: str | None
    retrieved_at: str | None
    license: str | None
    rank: int
    score: float
    year: int | None
    is_retracted: bool | None


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    corpus: Corpus
    evidence: tuple[Evidence, ...]


class EvidenceBackend(Protocol):
    @property
    def corpus(self) -> Corpus: ...

    def retrieve_evidence(
        self, query: str, paper_ids: Sequence[str], k: int, *,
        year_from: int | None = None, year_to: int | None = None,
    ) -> RetrievalResult: ...


def validate_retrieval(query: str, paper_ids: Sequence[str], k: int) -> None:
    validate_text(query, "Retrieval query", MAX_QUERY_LENGTH)
    query.encode("utf-8")
    if type(k) is not int or not 1 <= k <= MAX_K:
        raise ValueError("Invalid retrieval limit")
    if not isinstance(paper_ids, (tuple, list)) or not 1 <= len(paper_ids) <= MAX_PAPER_IDS:
        raise ValueError("Select 1 to 20 indexed paper IDs")
    for paper_id in paper_ids:
        validate_text(paper_id, "Paper ID", 120)
    if len(set(paper_ids)) != len(paper_ids):
        raise ValueError("Duplicate paper ID")


def evidence_in_scope(
    year: int | None, is_retracted: bool | None, year_from: int | None, year_to: int | None,
) -> bool:
    if is_retracted is not False and is_retracted is not None:
        return False
    if year_from is None and year_to is None:
        return True
    return (
        type(year) is int
        and (year_from is None or year >= year_from)
        and (year_to is None or year <= year_to)
    )


def _evidence(source: SourceDocument, chunk: DocumentChunk, rank: int, score: float) -> Evidence:
    return Evidence(
        stable_id("evidence", chunk.chunk_id), chunk.chunk_id, source.document_id, source.paper_id,
        chunk.excerpt, source.source_url, source.section, chunk.start, chunk.end,
        chunk.content_sha256, source.content_sha256, source.access_level, source.provider,
        source.corpus, source.doi, source.retrieved_at, source.license, rank, score, source.year, source.is_retracted,
    )


class ChromaEvidenceStore:
    """A persistent local corpus. Use one owning process for a given database path."""

    def __init__(
        self, path: Path, embedding: EmbeddingProvider, corpus: Corpus, config: Chunking = Chunking(),
    ) -> None:
        from chromadb import PersistentClient
        from chromadb.config import Settings

        identity = embedding.identity
        if corpus not in ("academic", "synthetic") or identity.content_tokens <= config.overlap:
            raise ValueError("Invalid corpus or chunking configuration")
        self._corpus = corpus
        self._embedding = embedding
        self._config = config
        self._version = config.version(identity.content_tokens)
        descriptor = json.dumps([corpus, asdict(identity), self._version], sort_keys=True)
        self.collection_name = "rp-v1-" + sha256(descriptor)
        client = PersistentClient(
            path=str(path),
            settings=Settings(
                anonymized_telemetry=False, chroma_otel_collection_endpoint="", chroma_otel_granularity="none",
            ),
        )
        self._client = client
        try:
            self._initialize(client, path, descriptor)
        except BaseException:
            client.close()
            raise

    def close(self) -> None:
        """Release the Chroma system before removing an owned index directory."""
        self._client.close()

    def _initialize(self, client, path: Path, descriptor: str) -> None:
        self._collection = client.get_or_create_collection(
            self.collection_name, configuration={"hnsw": {"space": "cosine"}},
            embedding_function=None, metadata={"identity": descriptor},
        )
        if (
            self._collection.metadata != {"identity": descriptor}
            or self._collection.configuration_json["hnsw"]["space"] != "cosine"
        ):
            raise ValueError("Incompatible Chroma collection configuration")
        self._db_path = path / "sources.sqlite3"
        self._batch_size = client.get_max_batch_size()
        with self._transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version != MANIFEST_VERSION and (
                version != 0 or db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sources'"
                ).fetchone()
            ):
                raise ValueError("Incompatible source manifest. Re-ingest papers into a fresh index directory.")
            db.execute("""
                CREATE TABLE IF NOT EXISTS sources (
                    collection TEXT NOT NULL, paper_id TEXT NOT NULL,
                    source TEXT NOT NULL, chunks TEXT NOT NULL,
                    PRIMARY KEY (collection, paper_id)
                )
                """)
            db.execute(f"PRAGMA user_version = {MANIFEST_VERSION}")

    @property
    def corpus(self) -> Corpus:
        return self._corpus

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._db_path, timeout=1.0)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def _load(
        self, db: sqlite3.Connection, paper_id: str,
    ) -> tuple[SourceDocument, dict[str, DocumentChunk]] | None:
        row = db.execute(
            "SELECT source, chunks FROM sources WHERE collection = ? AND paper_id = ?",
            (self.collection_name, paper_id),
        ).fetchone()
        if row is None:
            return None
        source = SourceDocument(**json.loads(row[0]))
        validate_paper_id(paper_id, self.corpus)
        labels = ("openalex", "abstract") if self.corpus == "academic" else ("fixture", "synthetic")
        if (
            source.corpus != self.corpus or source.paper_id != paper_id
            or (source.provider, source.access_level) != labels or source.section != "abstract"
            or source.content_sha256 != sha256(source.text)
            or source.document_id != stable_id("doc", paper_id, source.section, source.content_sha256)
        ):
            raise ValueError("Invalid stored source provenance")
        chunks = {}
        for chunk_id, start, end in json.loads(row[1]):
            chunk = make_chunk(source, start, end, self._version)
            if chunk_id != chunk.chunk_id:
                raise ValueError("Invalid stored chunk identity")
            chunks[chunk_id] = chunk
        return source, chunks

    def ingest(self, paper: Paper) -> tuple[DocumentChunk, ...]:
        """Publish a complete source revision after all its vectors are durable."""
        source = ingest_abstract(paper, self.corpus)
        chunks = chunk_document(
            source, self._embedding.offsets, self._config, self._embedding.identity.content_tokens,
        ) if source else ()
        active_ids = {chunk.chunk_id for chunk in chunks}
        with self._transaction() as db:
            existing = self._load(db, paper.paper_id)
            if existing is None or active_ids != existing[1].keys():
                for index in range(0, len(chunks), self._batch_size):
                    batch = chunks[index:index + self._batch_size]
                    vectors = self._embed([chunk.excerpt for chunk in batch])
                    self._collection.upsert(
                        ids=[chunk.chunk_id for chunk in batch], embeddings=vectors,
                        metadatas=[
                            {"paper_id": chunk.paper_id, "chunk_id": chunk.chunk_id,
                             "document_id": chunk.document_id, "content_sha256": chunk.content_sha256,
                             "start": chunk.start, "end": chunk.end}
                            for chunk in batch
                        ],
                    )
            if source and chunks:
                db.execute(
                    "INSERT INTO sources VALUES (?, ?, ?, ?) ON CONFLICT(collection, paper_id) "
                    "DO UPDATE SET source = excluded.source, chunks = excluded.chunks",
                    (self.collection_name, paper.paper_id, json.dumps(asdict(source)),
                     json.dumps([(chunk.chunk_id, chunk.start, chunk.end) for chunk in chunks])),
                )
            else:
                db.execute("DELETE FROM sources WHERE collection = ? AND paper_id = ?",
                           (self.collection_name, paper.paper_id))
        # Re-read the active manifest under the lock to avoid pruning a newer revision.
        with self._transaction() as db:
            current = self._load(db, paper.paper_id)
            active = current[1].keys() if current else ()
            indexed = self._collection.get(where={"paper_id": paper.paper_id}, include=[])["ids"]
            stale = sorted(set(indexed).difference(active))
            for index in range(0, len(stale), self._batch_size):
                self._collection.delete(ids=stale[index:index + self._batch_size])
        return chunks

    def corpus_revision(self, paper_ids: Sequence[str]) -> str:
        """Hash current eligible manifest identities without running an embedding query."""
        identities = []
        with self._transaction() as db:
            for paper_id in sorted(set(paper_ids)):
                current = self._load(db, paper_id)
                if current is None:
                    raise ValueError("Eligible paper is missing from the index")
                source, chunks = current
                identity = asdict(source)
                del identity["retrieved_at"], identity["text"]
                identities.append((identity, sorted(chunks)))
        return sha256(json.dumps(identities, separators=(",", ":")))

    def bound_host_query(self, query: str) -> str:
        """Fit a host-generated query to the active embedding tokenizer."""
        text = query[:MAX_QUERY_LENGTH].strip()
        offsets = self._embedding.offsets(text)
        limit = self._embedding.identity.content_tokens
        if len(offsets) > limit:
            text = text[:offsets[limit - 1][1]].rstrip()
        return text if offsets else ""

    def _embed(self, texts: list[str]) -> list[list[float]]:
        return checked_vectors(self._embedding.embed(texts), len(texts), self._embedding.identity.dimension)

    def retrieve_evidence(
        self, query: str, paper_ids: Sequence[str], k: int, *,
        year_from: int | None = None, year_to: int | None = None,
    ) -> RetrievalResult:
        validate_retrieval(query, paper_ids, k)
        validate_filters(year_from, year_to, k)
        for paper_id in paper_ids:
            validate_paper_id(paper_id, self.corpus)
        with self._transaction() as db:
            if not db.execute("SELECT 1 FROM sources WHERE collection = ? LIMIT 1",
                              (self.collection_name,)).fetchone():
                return RetrievalResult(self.corpus, ())
            candidates: dict[str, tuple[SourceDocument, DocumentChunk]] = {}
            for paper_id in paper_ids:
                stored = self._load(db, paper_id)
                if stored is None:
                    raise ValueError("Paper ID is not indexed in the selected corpus")
                source, chunks = stored
                if not evidence_in_scope(source.year, source.is_retracted, year_from, year_to):
                    continue
                candidates.update((chunk_id, (source, chunk)) for chunk_id, chunk in chunks.items())
            if not candidates:
                return RetrievalResult(self.corpus, ())
            hits = self._collection.query(
                query_embeddings=self._embed([query]), n_results=min(k, len(candidates)),
                where={"$and": [{"paper_id": {"$in": list(paper_ids)}},
                                {"chunk_id": {"$in": list(candidates)}}]},
                include=["distances", "metadatas"],
            )
            ids, distances, metadata = hits["ids"][0], hits["distances"][0], hits["metadatas"][0]
            if len(ids) != min(k, len(candidates)) or len(set(ids)) != len(ids):
                raise ValueError("Incomplete or duplicate vector hits")
            results = []
            for rank, (chunk_id, distance, meta) in enumerate(zip(ids, distances, metadata, strict=True), 1):
                source, chunk = candidates[chunk_id]
                if meta != {
                    "paper_id": chunk.paper_id, "chunk_id": chunk_id, "document_id": chunk.document_id,
                    "content_sha256": chunk.content_sha256, "start": chunk.start, "end": chunk.end,
                } or not math.isfinite(distance) or not -1e-5 <= distance <= 2 + 1e-5:
                    raise ValueError("Invalid vector hit")
                score = max(-1.0, min(1.0, 1.0 - distance))
                results.append(_evidence(source, chunk, rank, score))
            return RetrievalResult(self.corpus, tuple(results))

    def validate_source_title(self, paper_id: str, title: str | None) -> bool:
        with self._transaction() as db:
            stored = self._load(db, paper_id)
            return stored is not None and stored[0].title == title

    def validate_evidence(self, evidence: Evidence) -> bool:
        with self._transaction() as db:
            stored = self._load(db, evidence.paper_id)
            if stored is None:
                return False
            source, chunks = stored
            chunk = chunks.get(evidence.chunk_id)
            return (
                chunk is not None and evidence_in_scope(source.year, source.is_retracted, None, None)
                and evidence.is_retracted is source.is_retracted
                and type(evidence.year) is type(source.year)
                and type(evidence.rank) is int and 1 <= evidence.rank <= MAX_K
                and type(evidence.start) is int and type(evidence.end) is int
                and type(evidence.score) in (float, int) and math.isfinite(evidence.score) and -1 <= evidence.score <= 1
                and evidence == _evidence(source, chunk, evidence.rank, evidence.score)
            )
