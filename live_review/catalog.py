"""Bounded, paginated Europe PMC metadata collection for a single review."""
import json
import re
import time
from collections.abc import Callable

import httpx

from .literature import EuropePMC, record, valid_query

PAGE_SIZE = 50
PER_QUERY = 200
MAX_QUERIES = 7


class Catalog(EuropePMC):
    """Keep the first provider record and trace all queries that retrieved it."""

    def __init__(self, client: httpx.Client, deadline: float, log: Callable[[str], None]):
        super().__init__(client, deadline, log)
        self.matches: dict[str, list[int]] = {}
        self.preprints: set[str] = set()
        self._aliases: dict[str, str] = {}
        self._by_doi: dict[str, str] = {}
        self._next_request = 0.0

    def _page(self, query: str, cursor: str) -> dict:
        params = {
            "query": f"({query}) AND SRC:MED", "format": "json",
            "resultType": "core", "pageSize": PAGE_SIZE, "cursorMark": cursor,
        }
        for attempt in range(2):
            if max(time.monotonic(), self._next_request) >= self.deadline:
                raise TimeoutError
            time.sleep(max(0, self._next_request - time.monotonic()))
            self._next_request = time.monotonic() + 0.35
            delay = 1
            try:
                return json.loads(self.get("search", params, 8_000_000))
            except httpx.HTTPStatusError as exc:
                if attempt or exc.response.status_code not in {408, 429, 500, 502, 503, 504}:
                    raise
                retry_after = exc.response.headers.get("Retry-After", "1")
                if not re.fullmatch(r"[0-9]{1,2}", retry_after) or int(retry_after) > 10:
                    raise
                delay = max(1, int(retry_after))
            except httpx.TransportError:
                if attempt:
                    raise
            self.log("Europe PMC 暂时不可用，将重试当前页一次")
            self._next_request = time.monotonic() + delay
        raise RuntimeError("检索重试次数已用尽")

    def _add(self, raw: dict, row: dict) -> None:
        try:
            paper = record(raw, require_abstract=False)
            types = f"{raw.get('pubType', '')} {(raw.get('pubTypeList') or {}).get('pubType', '')}".lower()
            if (not paper or "retract" in types
                    or str(raw.get("isRetracted", "")).lower() in {"y", "yes", "true", "1"}
                    or re.match(r"^\[?retract(ed|ion)\b", paper.title, re.I)):
                row["skipped"] += 1
                return
        except (AttributeError, TypeError, ValueError):
            row["skipped"] += 1
            return

        doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", paper.doi)
        pid = self._aliases.get(paper.pmid) or self._by_doi.get(doi) or paper.pmid
        self._aliases[paper.pmid] = pid
        if doi:
            self._by_doi.setdefault(doi, pid)
            self.seen_dois.add(doi)
        if pid not in self.papers:
            self.papers[pid] = paper
            self.matches[pid] = []
            row["selected"].append(pid)
        elif pid == paper.pmid and paper.abstract and not self.papers[pid].abstract:
            # Enrich a title-only hit without mixing text from different PMIDs.
            self.papers[pid] = paper
        if "preprint" in types:
            self.preprints.add(pid)
        if len(self.queries) not in self.matches[pid]:
            self.matches[pid].append(len(self.queries))

    def _collect_one(self, row: dict) -> None:
        cursor, seen = "*", set()
        for _ in range(PER_QUERY // PAGE_SIZE):
            seen.add(cursor)
            page = self._page(row["query"], cursor)
            total = int(page["hitCount"])
            if total < 0:
                raise ValueError("Invalid hit count")
            if row["total"] is None:
                row["total"] = total
            records = page.get("resultList", {}).get("result", [])
            if not isinstance(records, list) or len(records) > PAGE_SIZE:
                raise ValueError("Invalid result page")
            row["fetched"] += len(records)
            for raw in records:
                self._add(raw, row)
            if row["fetched"] >= row["total"] or row["fetched"] >= PER_QUERY:
                break
            cursor = page.get("nextCursorMark")
            if not records or not isinstance(cursor, str) or not cursor or len(cursor) > 4096 or cursor in seen:
                row["error"] = "IncompletePage"
                break

    def collect(self, queries: list[str]) -> None:
        for query in queries:
            if len(self.queries) >= MAX_QUERIES:
                self.log(f"已达到 {MAX_QUERIES} 个检索式上限，剩余检索式未执行")
                break
            if not valid_query(query) or any(row["query"] == query for row in self.queries):
                self.log("已跳过无效或重复的检索式")
                continue
            row = dict(query=query, total=None, selected=[], fetched=0, skipped=0, truncated=False)
            self.queries.append(row)
            try:
                self._collect_one(row)
            except (httpx.HTTPError, TimeoutError, KeyError, ValueError, TypeError, AttributeError) as exc:
                row["error"] = type(exc).__name__
            row["truncated"] = "error" in row or row["fetched"] < row["total"]
            status = f" · 未完成（{row['error']}）" if "error" in row else " · 已截断" if row["truncated"] else ""
            total = row["total"] if row["total"] is not None else "未知"
            self.log(f"命中 {total} 条，获取 {row['fetched']} 条，新增 {len(row['selected'])} 篇，"
                     f"跳过 {row['skipped']} 条无效或撤稿记录{status} · {query}")
