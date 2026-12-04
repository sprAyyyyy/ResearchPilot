"""Read-only contracts and normalization for academic records."""

import re
from typing import Protocol
from urllib.parse import parse_qsl, unquote, urlsplit

from .schemas import Paper


class AcademicProvider(Protocol):
    async def search_papers(
        self, query: str, year_from: int | None = None,
        year_to: int | None = None, limit: int = 5,
    ) -> tuple[Paper, ...]: ...

    async def get_paper(self, paper_id: str) -> Paper: ...


def openalex_id(value: object) -> str:
    """Accept a bare work ID, an OpenAlex entity URL, or our stable ID."""
    if isinstance(value, str):
        match = re.fullmatch(r"(?:https://openalex\.org/|openalex:)?(w[1-9][0-9]{0,19})",
                             value.strip(), flags=re.IGNORECASE | re.ASCII)
        if match:
            return match[1].upper()
    raise ValueError("Expected an OpenAlex work ID")


def normalize_doi(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    doi = unquote(re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "",
                         value.strip(), flags=re.IGNORECASE)).strip().lower()
    return doi if re.fullmatch(r"10\.[0-9]{4,9}/[^\s\x00-\x1f\x7f]+", doi) else None


def reconstruct_abstract(index: object) -> str | None:
    if not isinstance(index, dict) or not index:
        return None
    tokens = {}
    for word, positions in index.items():
        if not isinstance(word, str) or not word.strip() or not isinstance(positions, list):
            return None
        for position in positions:
            if type(position) is not int or not 0 <= position < 50_000 or position in tokens:
                return None
            tokens[position] = word
    if not tokens or len(tokens) != max(tokens) + 1:
        return None
    return " ".join(tokens[i] for i in range(len(tokens)))


def _text(value: object) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _source_url(value: object, fallback: str) -> str:
    if isinstance(value, str) and not any(char.isspace() or ord(char) < 32 for char in value):
        try:
            parts = urlsplit(value)
            if (
                parts.scheme in {"https", "http"} and parts.hostname and parts.username is None
                and not any(name.casefold() == "api_key" for name, _ in parse_qsl(parts.query, keep_blank_values=True))
            ):
                return value
        except ValueError:
            pass
    return fallback


def normalize_work(raw: object, fetched_at: str) -> Paper | None:
    work = _mapping(raw)
    try:
        work_id = openalex_id(work.get("id"))
    except ValueError:
        return None
    authorships = work.get("authorships")
    authors = tuple(
        name for entry in authorships
        if (name := _text(_mapping(_mapping(entry).get("author")).get("display_name")))
    ) if isinstance(authorships, list) else ()
    abstract = reconstruct_abstract(work.get("abstract_inverted_index"))
    oa = _mapping(work.get("open_access"))
    year = work.get("publication_year")
    citations = work.get("cited_by_count")
    retracted = work.get("is_retracted")
    canonical_url = f"https://openalex.org/{work_id}"
    return Paper(
        paper_id=f"openalex:{work_id}", title=_text(work.get("title")) or _text(work.get("display_name")),
        authors=authors, year=year if type(year) is int and 1 <= year <= 9999 else None,
        doi=normalize_doi(work.get("doi")),
        source_url=_source_url(_mapping(work.get("primary_location")).get("landing_page_url"), canonical_url),
        source="openalex", openalex_id=canonical_url, abstract=abstract,
        citation_count=citations if type(citations) is int and citations >= 0 else None,
        provider="openalex", is_open_access=oa["is_oa"] if type(oa.get("is_oa")) is bool else None,
        open_access_status=_text(oa.get("oa_status")),
        is_retracted=retracted if type(retracted) is bool else None,
        access_level="abstract" if abstract else "metadata", fetched_at=fetched_at,
    )
