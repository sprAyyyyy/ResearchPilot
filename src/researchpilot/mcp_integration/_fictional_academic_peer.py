"""Fictional academic MCP peer for offline integration tests."""

import asyncio
import os
import sqlite3
import sys
from contextlib import closing
from functools import partial
from pathlib import Path

import httpx

from ..academic_accounting import append_event
from ..cache import PaperCache
from ..openalex import OpenAlexProvider
from .server import serve, serve_academic


async def main(marker: Path, scenario: str, accounting: Path, epoch_journal: Path | None) -> None:
    # These credentials are fixture constants. The peer accepts no credentials from its parent.
    if "OPENALEX_API_KEY" in os.environ or "OPENAI_API_KEY" in os.environ:
        raise RuntimeError("Unexpected credential environment")
    work = {"id": "https://openalex.org/W123", "title": "Mock academic metadata", "publication_year": 2024,
            "is_retracted": False, "primary_location": {"landing_page_url": "https://example.org/?token=private"}}
    if scenario in ("abstract", "refresh") or scenario.startswith("review_"):
        work["abstract_inverted_index"] = {"Academic": [0], "retrieval": [1]}

    def transport(request):
        assert request.url.host == "api.openalex.org"
        assert request.url.params["api_key"] == "mock-key"
        if epoch_journal is not None:
            with closing(sqlite3.connect(f"{epoch_journal.absolute().as_uri()}?mode=ro", uri=True)) as db:
                assert db.execute("SELECT reserved_usd,status FROM prospective_run").fetchall() == [
                    ("3.710592", "unresolved")
                ]
            assert accounting.read_text().splitlines()[-1].endswith(" started")
        with marker.open("a") as log:
            log.write(request.url.path + "\n")
        if request.url.path == "/rate-limit":
            if scenario == "review_startup_auth":
                return httpx.Response(401, text="raw private response")
            remaining = 0 if scenario == "review_startup_quota" else 1
            if scenario == "review_mid_quota" and marker.read_text().count("/rate-limit") == 2:
                remaining = 0
            return httpx.Response(200, json={"rate_limit": {"daily_budget_usd": 1, "prepaid_balance_usd": 0,
                                  "daily_remaining_usd": remaining, "endpoint_costs_usd": {"search": 0.001, "singleton": 0}}})
        if request.url.path == "/works":
            if scenario == "review_mid_auth" or (scenario == "review_auth_after_evidence" and "later" in request.url.params["search"]):
                return httpx.Response(403, text="raw private response")
            if scenario == "review_network":
                raise httpx.ConnectError("raw private response", request=request)
            return httpx.Response(200, json={"results": [work], "meta": {"count": 1}})
        assert request.url.path == "/works/W123"
        state = marker.with_suffix(".state")
        if state.exists():
            mode = state.read_text()
            if mode == "network_failure":
                raise httpx.ConnectError("mock upstream unavailable", request=request)
            if mode == "retracted":
                return httpx.Response(200, json=work | {"is_retracted": True})
        return httpx.Response(200, json=work)

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        cache = PaperCache(marker.with_suffix(".sqlite3"), 60)
        provider = OpenAlexProvider(
            http, api_key="mock-key", cache=cache, retries=0, refresh_singletons=scenario == "refresh",
            account_event=partial(append_event, accounting, durable=epoch_journal is not None),
        )
        if scenario.startswith("review_"):
            await serve_academic(provider)
        else:
            await serve(provider, "academic")


if __name__ == "__main__":
    marker = Path(sys.argv[1])
    asyncio.run(main(
        marker, sys.argv[2], Path(sys.argv[3]) if len(sys.argv) > 3 else marker.with_suffix(".accounting"),
        Path(sys.argv[4]) if len(sys.argv) > 4 else None,
    ))
