"""Anonymous first-page Crossref and OpenAlex discovery for non-medical topics."""
from __future__ import annotations

import json
import re
import time
from urllib.parse import quote

import httpx

from .catalog import MAX_QUERIES, Catalog
from .literature import Record, clean, valid_query

ENDPOINTS = {"Crossref": "https://api.crossref.org/works", "OpenAlex": "https://api.openalex.org/works"}
LIMIT = 40
CROSSREF_FIELDS = "DOI,title,author,abstract,container-title,published,type,update-to,updated-by"
OPENALEX_FIELDS = "id,doi,title,authorships,publication_year,primary_location,abstract_inverted_index,type,is_retracted"


def valid_phrase(query: str) -> bool:
    return (valid_query(query) and 3 <= len(query.strip()) <= 200 and ":" not in query and "/" not in query
            and bool(re.search(r"[a-zA-Z]", query)))


def _doi(value) -> str:
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", str(value or "").strip().lower())
    if (len(value) > 180 or not re.fullmatch(r"10\.\d{4,9}/[!-~]+", value)
            or re.search(r'[?#%\\<>"]', value) or {".", "..", ""}.intersection(value.split("/"))):
        return ""
    return value


def _text(value, limit=450) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    return clean(value)[:limit] if isinstance(value, str) else ""


def _abstract(index) -> str:
    """Do not create artificial contiguous evidence across missing or conflicting positions."""
    if not isinstance(index, dict) or not 1 <= len(index) <= 10000:
        return ""
    tokens = {}
    for word, positions in index.items():
        if not isinstance(positions, list) or not word.strip():
            return ""
        for pos in positions:
            if type(pos) is not int or not 0 <= pos < 10000 or pos in tokens:
                return ""
            tokens[pos] = word
    if not tokens or max(tokens) + 1 != len(tokens):
        return ""
    return _text(" ".join(tokens[i] for i in range(len(tokens))), 4000)


def _parse(provider: str, raw: dict) -> tuple[Record, bool]:
    title = _text(raw.get("title"))
    kind = _text(raw.get("type")).lower()
    if (not title or raw.get("is_retracted") or "retract" in kind
            or re.match(r"^\[?retract(?:ed|ion)\b", title, re.I)):
        raise ValueError("Missing title or withdrawn record")
    names = []
    work_id = ""
    if provider == "Crossref":
        doi = _doi(raw.get("DOI"))
        if not doi:
            raise ValueError("Invalid DOI")
        for field in ("update-to", "updated-by"):
            if any("retract" in _text(v.get("type")).lower() for v in raw.get(field) or []):
                raise ValueError("Withdrawn record")
        dates = (raw.get("published") or {}).get("date-parts") or [[]]
        year = str(dates[0][0]) if dates[0] else ""
        journal = _text(raw.get("container-title"))
        abstract = _text(raw.get("abstract"), 4000)
        for a in (raw.get("author") or [])[:300]:
            name = ", ".join(filter(None, (_text(a.get("family")), _text(a.get("given"))))) or _text(a.get("name"))
            if name:
                names.append(name[:180])
    else:
        work_id = str(raw.get("id") or "").removeprefix("https://openalex.org/")
        if not re.fullmatch(r"W[1-9][0-9]{0,15}", work_id):
            raise ValueError("Invalid OpenAlex ID")
        doi = _doi(raw.get("doi"))
        abstract = _abstract(raw.get("abstract_inverted_index"))
        year = str(raw.get("publication_year") or "")
        journal = _text(((raw.get("primary_location") or {}).get("source") or {}).get("display_name"))
        for a in (raw.get("authorships") or [])[:300]:
            name = _text((a.get("author") or {}).get("display_name"), 180)
            if name:
                names.append(name)
    paper = Record(pmid="", pmcid="", title=title, doi=doi, year=year if re.fullmatch(r"[0-9]{4}", year) else "",
                   authors="; ".join(names)[:2400], author_names=tuple(names), journal=journal, abstract=abstract,
                   license="", provider=provider, openalex_id=work_id, work_type=kind)
    return paper, kind in ("posted-content", "preprint") or raw.get("subtype") == "preprint"


class BroadCatalog(Catalog):
    def __init__(self, client, deadline, log):
        super().__init__(client, deadline, log)
        self.unavailable: dict[str, str] = {}

    def _request(self, provider, params=None, ident=""):
        url = ENDPOINTS[provider]
        if ident:
            url += "/" + quote(ident, safe="")
        for attempt in range(2):
            if max(time.monotonic(), self._next_request) >= self.deadline:
                raise TimeoutError
            time.sleep(max(0, self._next_request - time.monotonic()))
            self._next_request = time.monotonic() + (1.1 if provider == "Crossref" and not ident else 0.35)
            try:
                with self.client.stream("GET", url, params=params, follow_redirects=False,
                                        timeout=min(30, max(0.1, self.deadline-time.monotonic()))) as resp:
                    if resp.status_code in {401, 403, 429} or (provider == "OpenAlex" and resp.status_code == 503):
                        self.unavailable[provider] = f"匿名访问暂不可用 HTTP {resp.status_code}"
                    resp.raise_for_status()
                    data = bytearray()
                    for chunk in resp.iter_bytes(65536):
                        if time.monotonic() >= self.deadline:
                            raise TimeoutError
                        if len(data) + len(chunk) > 8_000_000:
                            raise ValueError("Metadata response exceeds limit")
                        data.extend(chunk)
                    return json.loads(data)
            except httpx.HTTPStatusError as exc:
                if attempt or provider in self.unavailable or exc.response.status_code not in {500, 502, 503, 504}:
                    raise
                delay = exc.response.headers.get("Retry-After", "2")
                if not re.fullmatch(r"[0-9]{1,2}", delay) or int(delay) > 10:
                    raise
                self._next_request = max(self._next_request, time.monotonic() + int(delay))
            except httpx.TransportError:
                if attempt:
                    raise
            self.log(f"{provider} 连接暂时不可用，重试一次")
        raise RuntimeError("Unreachable request state")

    def _merge(self, paper, preprint, row):
        uid = self._aliases.get(paper.uid) or self._by_doi.get(paper.doi, paper.uid)
        if (paper.doi and (self._by_doi.get(paper.doi, uid) != uid or
                           (uid in self.papers and _doi(self.papers[uid].doi) not in ("", paper.doi)))):
            row["skipped"] += 1
            return
        self._aliases[paper.uid] = uid
        if paper.doi:
            self._by_doi[paper.doi] = uid
            self.seen_dois.add(paper.doi)
        if uid not in self.papers:
            self.papers[uid] = paper
            self.matches[uid] = []
            row["selected"].append(uid)
        elif not self.papers[uid].abstract and paper.abstract:
            # Switch provenance entirely to the record that supplied the abstract.
            # Retain the original retrieval query numbers on the new canonical ID.
            if uid != paper.uid:
                del self.papers[uid]
                self.matches[paper.uid] = self.matches.pop(uid)
                for hit in self.queries:
                    hit["selected"] = [paper.uid if old == uid else old for old in hit["selected"]]
                if uid in self.preprints:
                    self.preprints.remove(uid)
                    preprint = True
                for alias, target in self._aliases.items():
                    if target == uid:
                        self._aliases[alias] = paper.uid
                for doi, target in self._by_doi.items():
                    if target == uid:
                        self._by_doi[doi] = paper.uid
                uid = paper.uid
            self.papers[uid] = paper
        if len(self.queries) not in self.matches[uid]:
            self.matches[uid].append(len(self.queries))
        if preprint:
            self.preprints.add(uid)

    def collect_broad(self, queries: list[str], providers: tuple[str, ...] = ("Crossref", "OpenAlex"),
                      *, abstract_only: bool | None = None):
        for query in queries:
            if not valid_phrase(query):
                self.log("已跳过无效的学科检索词")
                continue
            for provider in providers:
                if len(self.queries) >= MAX_QUERIES:
                    return
                if provider not in ENDPOINTS:
                    raise ValueError("Unsupported literature source")
                if provider in self.unavailable or any(
                        r.get("provider") == provider and r["query"] == query for r in self.queries):
                    continue
                first_crossref = not any(r.get("provider") == "Crossref" for r in self.queries)
                restrict = provider == "Crossref" and (first_crossref if abstract_only is None else abstract_only)
                row = dict(provider=provider, query=query, total=None, fetched=0, skipped=0,
                           selected=[], truncated=True, abstract_only=restrict)
                self.queries.append(row)
                try:
                    if provider == "Crossref":
                        params = {"rows": LIMIT, "query.bibliographic": query, "select": CROSSREF_FIELDS}
                        if restrict:
                            params["filter"] = "has-abstract:true"
                        msg = self._request(provider, params)["message"]
                        records, count = msg["items"], msg["total-results"]
                    else:
                        msg = self._request(provider, {"per_page": LIMIT, "search": query, "select": OPENALEX_FIELDS})
                        records, count = msg["results"], msg["meta"]["count"]
                    if not isinstance(records, list) or len(records) > LIMIT or type(count) is not int or count < 0:
                        raise ValueError("Invalid result page")
                    row.update(total=count, fetched=len(records), truncated=len(records) < count)
                    for raw in records:
                        try:
                            paper, preprint = _parse(provider, raw)
                        except (TypeError, ValueError, AttributeError, IndexError, KeyError):
                            row["skipped"] += 1
                            continue
                        self._merge(paper, preprint, row)
                except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError, RecursionError) as exc:
                    row["error"] = self.unavailable.get(provider, type(exc).__name__)
                    self.log(f"{provider} 检索未完成（{row['error']}）· {query}")
                    continue
                status = " · 仅首批" if row["truncated"] else ""
                scope = "（限有摘要）" if restrict else ""
                self.log(f"{provider}{scope} 命中 {count} 条，获取 {len(records)} 条，新增 {len(row['selected'])} 篇，"
                         f"跳过 {row['skipped']} 条无效或撤稿记录{status} · {query}")

    def refetch(self, sources: list[dict]) -> None:
        """Fetch only canonical singleton identifiers, never record-supplied URLs."""
        if len(sources) > 36:
            raise ValueError("Too many references")
        for source in sources:
            provider = source.get("provider")
            if provider == "Crossref":
                ident = _doi(source.get("doi"))
                if not ident or source.get("uid") != "doi:" + ident:
                    raise ValueError("Invalid Crossref reference")
                raw = self._request(provider, ident=ident)["message"]
            elif provider == "OpenAlex":
                ident = source.get("openalex_id")
                if not re.fullmatch(r"W[1-9][0-9]{0,15}", str(ident)) or source.get("uid") != ident:
                    raise ValueError("Invalid OpenAlex reference")
                raw = self._request(provider, ident=ident)
            else:
                raise ValueError("Unsupported reference provider")
            paper, preprint = _parse(provider, raw)
            if preprint or paper.uid != source["uid"] or paper.doi != source.get("doi", ""):
                raise ValueError("Reference changed on retrieval")
            self.papers[paper.uid] = paper
