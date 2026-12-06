"""Bounded OpenAlex Works API client."""

import asyncio
import json
import logging
import math
from collections.abc import Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from typing import Literal
from urllib.parse import unquote

import httpx

from .academic import normalize_work, openalex_id
from .academic_http import academic_http_client
from .academic_accounting import ACADEMIC_DISPATCH, ACADEMIC_HTTP_LIMIT
from .cache import PaperCache
from .schemas import FatalAcademicError, Paper, validate_filters, validate_text

_BASE_URL = "https://api.openalex.org"
_FIELDS = (
    "id,doi,title,authorships,publication_year,abstract_inverted_index,cited_by_count,"
    "primary_location,open_access,is_retracted"
)
_SEARCH_FILTERS = {"title": "title.search", "title_abstract": "title_and_abstract.search"}
SearchStrategy = Literal["broad", "title", "title_abstract"]
_MAX_PAGES = 3
_MAX_BODY = 4_000_000
_sensitive_http = ContextVar("openalex_sensitive_http", default=False)


def _safe_http_log(_record: logging.LogRecord) -> bool:
    return not _sensitive_http.get()


class OpenAlexError(Exception):
    """An error with a fixed diagnostic that can be displayed or traced."""


class OpenAlexFatalError(FatalAcademicError, OpenAlexError):
    """An allowlisted failure that must stop academic execution."""


class OpenAlexProvider:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        api_key: str | None = None,
        cache: PaperCache | None = None,
        cache_event: Callable[[Literal["hit", "miss"]], None] | None = None,
        retries: int = 2,
        timeout_seconds: float = 10,
        deadline_seconds: float = 30,
        refresh_singletons: bool = False,
        account_event: Callable[[int, int, str, str], None] | None = None,
    ) -> None:
        if type(retries) is not int or not 0 <= retries <= 3:
            raise ValueError("OpenAlex retries must be between 0 and 3")
        if any(not math.isfinite(value) or value <= 0 for value in (timeout_seconds, deadline_seconds)):
            raise ValueError("OpenAlex timeouts must be finite and positive")
        self._client = client
        self._search_strategy: SearchStrategy = "broad"
        self._api_key = api_key
        self._cache = cache
        self._cache_event = cache_event
        self._retries = retries
        self._refresh_singletons = refresh_singletons
        self._account_event = account_event
        self._http_attempts = 0
        self._timeout = timeout_seconds
        self._deadline = deadline_seconds
        # HTTPX logs URLs at INFO. HTTP Core debug events can include response headers.
        for name in ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2",
                     "httpcore.proxy", "httpcore.socks"):
            logging.getLogger(name).addFilter(_safe_http_log)

    @property
    def search_strategy(self) -> SearchStrategy:
        return self._search_strategy

    @classmethod
    @asynccontextmanager
    async def offline_discovery(
        cls, transport: httpx.MockTransport, strategy: SearchStrategy, *, cache: PaperCache | None = None,
    ):
        """Compare same-endpoint search filters on mocked responses with zero retries."""
        if not isinstance(transport, httpx.MockTransport) or strategy not in ("broad", *_SEARCH_FILTERS):
            raise ValueError("Expected a mock transport and a supported discovery strategy")
        async with academic_http_client(transport) as client:
            provider = cls(client, retries=0, cache=cache)
            provider._search_strategy = strategy
            yield provider

    def _lookup(self, identity: tuple) -> tuple[Paper, ...] | None:
        if self._cache is None:
            return None
        papers = self._cache.get("openalex", identity)
        if self._cache_event is not None:
            self._cache_event("miss" if papers is None else "hit")
        if papers is not None and self._account_event is not None:
            self._account_event(ACADEMIC_DISPATCH.get(), 0, "cache_hit", "hit")
        return papers

    def _store(self, identity: tuple, papers: tuple[Paper, ...]) -> None:
        if self._cache is not None:
            self._cache.put("openalex", identity, papers)

    async def search_papers(
        self, query: str, year_from: int | None = None,
        year_to: int | None = None, limit: int = 5,
    ) -> tuple[Paper, ...]:
        validate_text(query, "Query", 250)
        validate_filters(year_from, year_to, limit)
        query = query.strip()
        if self._api_key and self._api_key in query:
            raise ValueError("Query must not contain credentials")
        strategy = self._search_strategy
        if strategy != "broad" and any(char in query for char in ",:|!+\r\n"):
            raise ValueError("Unsupported field-search characters")
        identity = ("search", query, year_from, year_to, limit)
        if strategy != "broad":
            identity = (*identity, strategy)
        cached = self._lookup(identity)
        if cached is not None:
            return cached
        params = {"per_page": str(limit), "select": _FIELDS}
        filters = []
        if strategy == "broad":
            params["search"] = query
        else:
            filters.append(f"{_SEARCH_FILTERS[strategy]}:{query}")
        if year_from is not None:
            filters.append(f"from_publication_date:{year_from:04d}-01-01")
        if year_to is not None:
            filters.append(f"to_publication_date:{year_to:04d}-12-31")
        if filters:
            params["filter"] = ",".join(filters)
        deadline = asyncio.get_running_loop().time() + self._deadline
        try:
            async with asyncio.timeout_at(deadline):
                if self._api_key:
                    await self._check_free_budget(deadline)
                papers = await self._search_pages(params, limit, deadline)
        except TimeoutError:
            raise OpenAlexError("deadline") from None
        self._store(identity, papers)
        return papers

    async def _search_pages(self, params: dict[str, str], limit: int, deadline: float) -> tuple[Paper, ...]:
        papers: list[Paper] = []
        seen: set[str] = set()
        for page in range(1, _MAX_PAGES + 1):
            payload = await self._request("/works", params | {"page": str(page)}, deadline)
            rows = payload.get("results")
            if not isinstance(rows, list):
                raise OpenAlexError("invalid_response")
            fetched_at = datetime.now(UTC).isoformat()
            for row in rows:
                paper = normalize_work(row, fetched_at)
                if paper is None:
                    continue
                keys = {paper.paper_id}
                if paper.doi:
                    keys.add(paper.doi)
                if not seen.intersection(keys):
                    papers.append(paper)
                seen.update(keys)
                if len(papers) == limit:
                    return tuple(papers)
            if len(rows) < limit:
                break
            meta = payload.get("meta")
            count = meta.get("count") if isinstance(meta, dict) else None
            if type(count) is int and page * limit >= count:
                break
        return tuple(papers)

    async def get_paper(self, paper_id: str) -> Paper:
        work_id = openalex_id(paper_id)
        identity = ("get", work_id)
        cached = None if self._refresh_singletons else self._lookup(identity)
        expected_id = f"openalex:{work_id}"
        if cached:
            if cached[0].paper_id != expected_id:
                raise OpenAlexError("identity_mismatch")
            return cached[0]
        deadline = asyncio.get_running_loop().time() + self._deadline
        try:
            async with asyncio.timeout_at(deadline):
                raw = await self._request(f"/works/{work_id}", {"select": _FIELDS}, deadline)
        except TimeoutError:
            raise OpenAlexError("deadline") from None
        paper = normalize_work(raw, datetime.now(UTC).isoformat())
        if paper is None:
            raise OpenAlexError("invalid_response")
        if paper.paper_id != expected_id:
            raise OpenAlexError("identity_mismatch")
        self._store(identity, (paper,))
        return paper

    async def preflight_free_run(self, max_searches: int) -> None:
        if not self._api_key or not 1 <= max_searches <= 12:
            raise OpenAlexFatalError("academic_quota_unverified", "free_quota_unverified")
        deadline = asyncio.get_running_loop().time() + self._deadline
        async with asyncio.timeout_at(deadline):
            await self._check_free_budget(deadline, searches=max_searches, require_free_singleton=True)

    async def _check_free_budget(
        self, deadline: float, *, searches: int = 1, require_free_singleton: bool = False,
    ) -> None:
        # Reserve enough for every possible search attempt. The quota endpoint is free.
        payload = await self._request("/rate-limit", {}, deadline)
        quota = payload.get("rate_limit")
        if not isinstance(quota, dict):
            raise OpenAlexFatalError("academic_quota_unverified", "free_quota_unverified")
        prepaid = quota.get("prepaid_balance_usd")
        if type(prepaid) in (int, float) and prepaid > 0:
            raise OpenAlexFatalError("academic_paid_usage_risk", "free_quota_unverified")
        daily = quota.get("daily_budget_usd")
        if type(prepaid) not in (int, float) or prepaid != 0 or type(daily) not in (int, float) or daily != 1:
            raise OpenAlexFatalError("academic_quota_unverified", "free_quota_unverified")
        costs = quota.get("endpoint_costs_usd")
        price = costs.get("search") if isinstance(costs, dict) else None
        remaining = quota.get("daily_remaining_usd")
        if any(type(value) not in (float, int) or not 0 <= value <= 1 for value in (price, remaining)):
            raise OpenAlexFatalError("academic_quota_unverified", "free_quota_unverified")
        if require_free_singleton and type(costs.get("singleton")) in (int, float) and costs["singleton"] > 0:
            raise OpenAlexFatalError("academic_paid_usage_risk", "free_quota_unverified")
        if require_free_singleton and (type(costs.get("singleton")) not in (int, float) or costs["singleton"] != 0):
            raise OpenAlexFatalError("academic_quota_unverified", "free_quota_unverified")
        if Decimal(str(remaining)) < Decimal(str(price)) * _MAX_PAGES * (self._retries + 1) * searches:
            raise OpenAlexFatalError("academic_free_quota_exhausted", "daily_quota_exhausted")

    async def _request(self, path: str, params: dict[str, str], deadline: float) -> dict:
        if self._api_key:
            params = params | {"api_key": self._api_key}
        loop = asyncio.get_running_loop()
        for attempt in range(self._retries + 1):
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise OpenAlexError("deadline")
            delay = 0.25 * 2**attempt
            account = self._account_event
            kind = "quota" if path == "/rate-limit" else "search_page" if path == "/works" else "singleton"
            outcome = "failed"
            if account is not None:
                if self._http_attempts >= ACADEMIC_HTTP_LIMIT:
                    raise OpenAlexFatalError("academic_quota_unverified", "academic_http_attempt_limit")
                self._http_attempts += 1
                ordinal, dispatch = self._http_attempts, ACADEMIC_DISPATCH.get()
                account(dispatch, ordinal, kind, "started")
            token = _sensitive_http.set(True)
            try:
                async with self._client.stream(
                    "GET", _BASE_URL + path, params=params,
                    timeout=min(self._timeout, remaining), follow_redirects=False,
                ) as response:
                    payload = await self._read_json(response) if response.status_code in (200, 429) else {}
                    status = response.status_code
                    if status == 200:
                        outcome = "response"
                        return payload
                    if status == 429 and payload.get("reason") == "daily_budget":
                        raise OpenAlexFatalError("academic_free_quota_exhausted", "daily_quota_exhausted")
                    if status == 402:
                        raise OpenAlexFatalError("academic_paid_usage_risk", "http_402")
                    if status in (401, 403):
                        raise OpenAlexFatalError("academic_authentication_failed", f"http_{status}")
                    if status != 429 and not 500 <= status <= 599:
                        raise OpenAlexError(f"http_{status}")
                    error = "rate_limited" if status == 429 else f"http_{status}"
                    delay = max(delay, _retry_after(response.headers.get("Retry-After")))
            except asyncio.CancelledError:
                outcome = "cancelled"
                raise
            except httpx.TimeoutException:
                error = "network_timeout"
            except httpx.RequestError:
                error = "network_error"
            finally:
                _sensitive_http.reset(token)
                if account is not None:
                    account(dispatch, ordinal, kind, outcome)
            if attempt == self._retries:
                raise OpenAlexError(error)
            if delay >= deadline - loop.time():
                raise OpenAlexError(error)
            await asyncio.sleep(delay)
        raise AssertionError("Retry loop must return or raise")

    async def _read_json(self, response: httpx.Response) -> dict:
        body = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=8192):
            body.extend(chunk)
            if len(body) > _MAX_BODY:
                raise OpenAlexError("response_too_large")
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            payload = None
        if response.status_code == 429:
            return payload if isinstance(payload, dict) else {}
        if not isinstance(payload, dict):
            raise OpenAlexError("invalid_response")
        # The quota endpoint documents an echoed api_key. Allow only its quota block.
        if response.request.url.path == "/rate-limit":
            return {"rate_limit": payload.get("rate_limit")}
        if self._api_key:
            try:
                serialized = json.dumps(payload, ensure_ascii=False)
            except RecursionError:
                raise OpenAlexError("invalid_response") from None
            if self._api_key in unquote(serialized):
                raise OpenAlexError("invalid_response")
        return payload


def _retry_after(value: str | None) -> float:
    if not value:
        return 0
    try:
        seconds = float(value)
        return max(0, seconds) if math.isfinite(seconds) else 0
    except ValueError:
        try:
            after = parsedate_to_datetime(value)
            return max(0, (after - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return 0
