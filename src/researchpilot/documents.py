"""Abstract ingestion and verifiable source slices."""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .academic import openalex_id
from .schemas import Paper

Corpus = Literal["academic", "synthetic"]
Access = Literal["abstract", "synthetic"]
Offsets = Callable[[str], list[tuple[int, int]]]


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stable_id(prefix: str, *values: str | int) -> str:
    return f"{prefix}:{sha256(json.dumps(values, separators=(',', ':')))}"


@dataclass(frozen=True, slots=True)
class SourceDocument:
    document_id: str
    paper_id: str
    doi: str | None
    provider: Literal["openalex", "fixture"]
    source_url: str | None
    section: str
    access_level: Access
    retrieved_at: str | None
    content_sha256: str
    license: str | None
    corpus: Corpus
    text: str
    year: int | None
    is_retracted: bool | None
    title: str | None = None


@dataclass(frozen=True, slots=True)
class DocumentChunk:
    chunk_id: str
    document_id: str
    paper_id: str
    excerpt: str
    start: int
    end: int
    content_sha256: str
    chunking_version: str


def validate_paper_id(paper_id: str, corpus: Corpus) -> None:
    if corpus == "academic" and paper_id == f"openalex:{openalex_id(paper_id)}":
        return
    if corpus == "synthetic" and re.fullmatch(r"fixture-[A-Za-z0-9_-]{1,100}", paper_id):
        return
    raise ValueError("Expected a canonical paper ID in the selected corpus")


def ingest_abstract(paper: Paper, corpus: Corpus) -> SourceDocument | None:
    """Keep Day 2's canonical text and metadata; unknown rights stay unknown."""
    if corpus not in ("academic", "synthetic"):
        raise ValueError("Unknown corpus")
    academic = corpus == "academic"
    labels = (paper.source, paper.provider)
    expected = ("openalex", "openalex") if academic else ("synthetic_fixture", "fixture")
    validate_paper_id(paper.paper_id, corpus)
    if labels != expected or (
        academic and paper.openalex_id != f"https://openalex.org/{openalex_id(paper.paper_id)}"
    ):
        raise ValueError("Paper provenance does not match corpus")
    access: Access = "abstract" if academic else "synthetic"
    if academic and paper.access_level == "metadata":
        return None
    if paper.access_level != access:
        raise ValueError("Paper access level does not match abstract ingestion")
    if not paper.abstract or not paper.abstract.strip():
        return None
    digest = sha256(paper.abstract)
    return SourceDocument(
        stable_id("doc", paper.paper_id, "abstract", digest),
        paper.paper_id, paper.doi, paper.provider, paper.source_url, "abstract",
        access, paper.fetched_at, digest, paper.license, corpus, paper.abstract, paper.year, paper.is_retracted,
        paper.title,
    )


@dataclass(frozen=True, slots=True)
class Chunking:
    size: int = 180
    overlap: int = 30

    def __post_init__(self) -> None:
        if type(self.size) is not int or type(self.overlap) is not int or not 0 <= self.overlap < self.size:
            raise ValueError("Expected 0 <= overlap < size")

    def version(self, token_limit: int) -> str:
        return f"slice-v1-{self.size}-{self.overlap}-{token_limit}"


def make_chunk(source: SourceDocument, start: int, end: int, version: str) -> DocumentChunk:
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(source.text):
        raise ValueError("Invalid source offsets")
    excerpt = source.text[start:end]
    return DocumentChunk(
        stable_id("chunk", source.document_id, start, end, version),
        source.document_id, source.paper_id, excerpt, start, end, sha256(excerpt), version,
    )


def chunk_document(
    source: SourceDocument, tokenize: Offsets, config: Chunking, token_limit: int,
) -> tuple[DocumentChunk, ...]:
    """Offsets are half-open Unicode code point offsets in SourceDocument.text."""
    size = min(config.size, token_limit)
    if size <= config.overlap:
        raise ValueError("Token capacity must exceed overlap")
    text = source.text
    spans = tokenize(text) if text.strip() else []
    chunks = []
    first = 0
    while first < len(spans):
        last = min(first + size, len(spans))
        start = 0 if first == 0 else spans[first][0]
        end = len(text) if last == len(spans) else spans[last][0]
        # A substring can tokenize differently when it starts inside a word.
        while end <= start or not 0 < len(tokenize(text[start:end])) <= size:
            last -= 1
            if last <= first:
                raise ValueError("Tokenizer cannot encode a nonempty source slice within chunk size")
            end = spans[last][0]
        chunks.append(make_chunk(source, start, end, config.version(token_limit)))
        if last == len(spans):
            break
        first = max(first + 1, last - config.overlap)
        while first < last and spans[first][0] <= start:
            first += 1
    return tuple(chunks)
