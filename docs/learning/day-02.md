# Day 2 · Academic search and provenance

## Walk through a request

1. **REST APIs.** In `src/researchpilot/openalex.py`, `search_papers` sends a
   read-only `GET /works` with a keyword query, inclusive date filters when
   supplied, a field selection, and a page number. `get_paper` requests
   `GET /works/{id}`. The client encodes the parameters for you. Search receives
   a list envelope, while singleton lookup receives one work object. Read the
   [OpenAlex API reference](https://help.openalex.org/api/),
   [filters](https://help.openalex.org/api/filtering/), and
   [pagination guide](https://help.openalex.org/api/paging/).
2. **Asynchronous HTTP.** `OpenAlexProvider._request` uses an injected
   `httpx.AsyncClient`. Awaiting the response and retry sleep yields control
   to the event loop. Each request has an HTTP timeout, while
   `asyncio.timeout_at` bounds the entire provider operation. The agent's
   enclosing deadline can cancel it earlier. Pages run sequentially, and the
   client refuses redirects.
3. **Provider abstraction.** `AcademicProvider` in
   `src/researchpilot/academic.py` defines the typed search and lookup
   operations. `ToolRegistry` in `tools.py` binds those operations only when
   an academic provider is injected. `run_agent` enforces the budgets and
   calls the registry. The CLI can use the same provider without a model.
   Tests swap the HTTP transport while exercising the real adapter.
   For model-driven research, pass `ToolRegistry.for_academic(academic)` as
   `tool_registry` to `OpenAIProvider`. The adapter advertises that
   registry's JSON specifications, and `run_agent` uses the same registry
   to validate and dispatch tool calls. The academic registry contains only
   the two OpenAlex tools. `system_instructions`, `first_tool_choice`, and
   `tool_choice` configure the prompt and selection policy.
4. **Normalization.** `normalize_work` converts nested authorships and
   open-access metadata into `Paper`. An invalid work ID prevents stable
   identification, so the record is skipped. For singleton lookups, the
   canonical returned ID must match the request. A mismatched work or
   redirect fails before the response can populate the cache. Missing titles, years,
   citation counts, or flags remain unknown. The citation count `0` and
   retraction flag `false` retain their distinct meanings.
5. **DOI deduplication.** `normalize_doi` strips recognized resolver prefixes,
   decodes URL escapes, and lowercases the DOI. `_search_pages` keeps the first
   ranked record for each encountered DOI or provider ID and tracks both keys
   across pages. An OpenAlex-based stable ID stays usable when the DOI is absent.
6. **Inverted indexes.** `reconstruct_abstract` turns
   `{"retrieval":[1,3],"Fast":[0],"beats":[2]}` into
   `Fast retrieval beats retrieval`. Each number is a zero-based token position.
   Overlaps, gaps, and invalid positions leave the abstract unknown.
7. **SQLite and TTL.** `PaperCache` in `cache.py` hashes the operation and
   normalized argument tuple and stores records under provider and schema
   version. A hit skips HTTP and preserves the original `fetched_at`. At
   `age >= TTL` the next lookup misses. An atomic upsert refreshes a complete
   result. An empty successful list is cached. Cache schema version 2 bypasses
   entries written before the singleton identity validation. HTTP GET is read-only with
   respect to scholarly records, but repeat searches can still consume quota.
8. **Rate limits and backoff.** `_request` retries temporary 429 responses,
   5xx responses, and transport errors up to the configured cap. Delays start
   at 250 ms and double. A valid `Retry-After` can lengthen the wait.
   `reason=daily_budget` exits immediately. A failed 403 also exits
   immediately. The authenticated search preflight checks free-tier balance.
   See [authentication](https://help.openalex.org/api/authentication/),
   [error handling](https://help.openalex.org/api/errors/), and
   [operation costs](https://help.openalex.org/access/example-costs/).
9. **Provenance.** `Paper.source`, `provider`, `openalex_id`, `source_url`,
   `access_level`, and `fetched_at` identify where the record came from and
   what content was acquired. OpenAlex may say a work is open access while
   ResearchPilot has only metadata or an abstract. `full_text` is reserved
   in the schema. This implementation never emits it. Fixture provenance
   marks original synthetic examples. OpenAlex publishes its dataset under
   [CC0](https://help.openalex.org/access/pricing/). Landing-page documents
   may have different terms.

## Reproduce

```sh
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
uv run --locked --offline python -m researchpilot.cli
```

With the Cloud HTTP secret bound and access to `api.openalex.org`, use a
fresh demo cache path, then run the same command twice.

```sh
uv run --locked --offline python -m researchpilot.cli --academic-search "information retrieval" --limit 1 --cache-path .cache/learn-day02.sqlite3
uv run --locked --offline python -m researchpilot.cli --academic-search "information retrieval" --limit 1 --cache-path .cache/learn-day02.sqlite3
```

The first run should log `miss` and `live OpenAlex` on stderr. The second
should log `hit` and `cached OpenAlex` with the same retrieval timestamp.
The CLI writes JSON on stdout. `--year-from` and `--year-to` are optional.
`ACADEMIC_CACHE_TTL_SECONDS` defaults to 86400. Set it to 0 to bypass the
cache. The uv offline flag makes package resolution offline. The explicit
academic CLI mode still allows API requests on a cache miss.

The Day 2 run retrieved `openalex:W1660390307`, *Modern Information
Retrieval* (1999), then served the same record from the cache. OpenAlex
provided an abstract and returned no DOI. Its open-access flag was false.
The work is a direct example of why content retrieved and OA status have
separate fields. [OpenAlex work record](https://openalex.org/W1660390307)

## Debug an API failure offline

```sh
uv run --locked --offline pytest -q tests/test_day02.py -k 'retry_after or http_errors'
```

The mocked 429 case with `Retry-After: 2` waits two seconds in the app's
retry schedule, simulated by the test. The daily-budget response leaves
the retry schedule empty. A mocked 503 with a delay beyond the remaining
deadline returns its sanitized status after one attempt. Inspect the
asserted attempt counts to see which branch ran.

## Independent exercise

Reproduce the two-run demo and explain the tradeoff between a long TTL and
fresh retraction metadata. Then add a MockTransport test for a past HTTP-date
`Retry-After` on a 503 response. Capture the scheduled sleeps, return a work
on the second attempt, and assert that the provider uses its 250 ms backoff
instead of sleeping for a negative interval. Run the new test without network.

## Interview questions

1. **Why combine socket timeouts and a deadline?** Socket timeouts limit
   individual network operations. The deadline limits the total duration of
   paging, I/O, and retry waits.
2. **Why cache an empty list?** It is a successful observation with a limited
   lifetime. A repeated query can reuse it and save quota. Failed responses
   use a separate error path and never populate the cache.
3. **Why keep the OpenAlex ID when a DOI is available?** The work ID addresses
   the provider resource. The DOI is useful for duplicate detection, and many
   legitimate records have no DOI.
4. **How would you tell a temporary 429 from a daily budget failure?** Read the
   documented `reason` field. Use `Retry-After` for temporary throttling if
   available. Stop retrying when the reason is `daily_budget`.
5. **What does an open-access paper with `access_level="metadata"` contain?**
   The provider marked the work as open access. The returned ResearchPilot
   record contains descriptive fields and no abstract or retrieved full text.
