# PRD — ResearchPilot
Version 0.1 proposed | Owner: project developer | 2026-12-03

## Problem and personas
Graduate researchers and applied AI engineers need a transparent first-pass literature investigation: find relevant papers, extract evidence, compare methods, identify contradictions and unanswered questions. Existing direct LLM responses can cite nonexistent papers or overstate what abstracts support.

## User journey
1. Enter English research question, optional years, max papers and source preference.
2. Agent generates 2–4 subquestions and search plan. UI exposes tool events (not private reasoning).
3. Investigator chooses search, metadata or evidence retrieval tools based on results; adjusts query if coverage is weak; bounded by budget.
4. Normalize/deduplicate candidate papers; rank; select evidence; produce claim/evidence ledger with section/offset/source and access level.
5. Verify each reference and support, retain contradictions, re-search at most twice; mark insufficient evidence.
6. Show report, evidence table, limitations, search history, latency and download Markdown/JSON. Week 2 supports approval and resume.

## Functional acceptance
| ID | Requirement | MVP gate |
|---|---|---|
| F01 | Question + filters | Validated length/date/limits; clear error |
| F02 | Structured research plan | 2–4 subquestions validated by schema |
| F03 | Academic API | OpenAlex live smoke with real metadata or honestly report blocker; mock offline tests |
| F04 | Normalize/dedupe | DOI canonicalization and source IDs; no fabricated IDs |
| F05 | RAG | Dense retrieval with stable chunk IDs; abstract-only explicitly labeled |
| F06 | Agent | Real model tool call, observation and conditional route; max 12 tool calls and 2 re-search rounds |
| F07 | MCP | Independently launch server; client discovers and calls read-only tool; trace proof |
| F08 | Evidence | Each factual claim maps to source and evidence span; invalid IDs rejected; uncertainty preserved |
| F09 | Report | Findings, comparison, disagreements, limitations, references; export Markdown + JSON |
| F10 | Web interface | FastAPI + Streamlit; reproducible local demo; failure states |
| F11 | Evaluation | Offline deterministic tests + 20-case smoke/development suite; record actual measurements |
| F12 | Week 2 | Second provider if feasible, hybrid retrieval, persistent checkpoints, approval, benchmark, Docker, CI |

## Nonfunctional
Bound model calls (default 8), tool calls (12), search rounds (2 additional), 20 candidates and 8 selected sources, per-request deadline 180s (configurable, measured not promised). External calls use bounded retries, timeouts, cache and quota handling. No claim without evidence, no unrestricted file/URL or shell access. API binds localhost by default; no multiuser production auth. Distinguish verified metadata from semantic claim support. Partial results clearly labeled. Do not send private inputs to cloud without user opt-in; no secret logging.

## Out of scope
Full systematic review/PRISMA, clinical advice, paywall bypass, PDF scraping at scale, automated manuscript authorship, enterprise tenancy, complex React frontend, autonomous background jobs, mandatory multi-agent, fine-tuning. Full text only for explicitly permitted sources; abstract-only findings must not imply full-paper reading.

## Success
MVP: reproducible live demo if credentials/connectivity permit, offline fixture path, real model tool-use trace, valid structured report. V1: independent held-out evaluation and release checklist, actual metrics (not promised). See eval/PROTOCOL.md.
