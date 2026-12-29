# Progress

Phase 0: design pack prepared; owner authorized public repository and initial documentation upload on 2026-12-03. Repository bootstrap verified locally on 2026-12-03 against baseline `fb1896a7a092f9e8837166e67b8cfd4e73b7ba14`.

| Milestone | Status | Evidence |
|---|---|---|
| Phase 0 design documents | Prepared | PRD, architecture, roadmap, evaluation protocol and prompts |
| Phase 0 environment bootstrap | Verified | Cloud Python 3.12.14 and uv 0.13.9 available |
| Phase 0 repository bootstrap | Verified locally | Locked sync, Ruff exit 0, pytest exit 0 (9 passed), standalone installed-package import |
| Day 1 agent foundation | Implemented and verified offline | Branch `day/01-foundation` from `8ff76db53346b7dff39c8b46cd2eb8567fd93012`. Ruff exit 0, pytest exit 0 (30 passed), offline CLI exit 0. Real-model smoke unrun. |
| Day 2 academic search | Implemented and verified | 2026-12-03. Branch `day/02-academic-search` from `689068c52f2dcfe010a0d6efe393ff18c2cce57f`. Locked sync, Ruff, and pytest exited 0 (78 passed). OpenAlex search and singleton lookup succeeded. Cache miss and hit reproduced. PR #3 review follow-up verified 83 passing offline tests. |
| Day 3 RAG and evidence retrieval | Implemented and pretrained verification complete | Tested PR #4 source `46c9a8ab7f5563a2f852cb461b49a70a6472aefe`. Offline 384-dimensional unit embeddings verified. MiniLM macro Recall@5 1.0000 vs token hash 0.6667. Free-tier OpenAlex abstract retrieval and evidence integrity verified. Ruff passed and all 151 full CPU tests passed. |
| Day 4 MCP server and client | Implemented and verified offline | Branch `day/04-mcp-integration` from verified main `97b05527a06faa58b5969e1df967ce47a72a7187`. Official SDK 2.3.0 negotiated `2026-07-28` over stdio. Ruff passed in both profiles. Lightweight suite 117 passed, 35 skipped. Full CPU/MCP suite 170 passed, zero skips. Four offline demos exited 0. Independent review fixes compose MCP papers with local RAG and support bounded escaped Unicode search. Review-fix rerun: 126 lightweight passed with 35 skips, and 182 full passed with zero skips. |
| Day 5 LangGraph research workflow | Implemented and verified offline | Branch `day/05-langgraph-workflow` from `f3429dbc49c4c8036c2a444c77c7fcf55d8f13b4`. Official LangGraph 1.2.25. Locked lightweight 126 passed, 36 skipped. Pre-submission full CPU/MCP/graph 221 passed, zero skips. Independent review fixes verified with 225 full tests, zero skips. All offline demos exited 0. |
| Day 6 report and application | Implemented and verified offline | Branch `day/06-product-interface` from verified post-merge main `63a4e6cf39867b873689eb6f692042bba46cd7e9`. Lightweight 126 passed, 37 skipped. Full CPU/RAG/semantic/MCP/graph/app 260 passed, zero skips. Both Ruff checks, CI XML gate, seven offline demos, real localhost API/UI integration, and Chromium exports passed. |
| Day 7A MVP preparation | Implemented offline; release blocked | Lightweight 144 passed with 42 skips. Full CPU profile 303 passed, zero skips. Both Ruff checks, CI XML gate, seven demos, focused application smokes, and synthetic replay passed. Tested code cd591bbb3481cb5d2e86847f2b77ad92e35396d9. |
| Day 8–13 optimization and evaluation | Not started | — |
| Day 14 release | Not started | — |

See [Handoff](docs/HANDOFF.md) for exact reproduction commands and remaining decisions.

Record date, commit SHA, task status, exact commands, pass/fail evidence, known blockers and next day for each update.

Day 6 pre-submission review rechecked the locked profiles, added source-title
validation and expired-run download feedback, and preserved
[the Chromium demonstration and sample exports](docs/demo/day-06/).

Day 6 independent review follow-up made native worker draining nonblocking
through repeated cancellation and added final run metrics validation. The
full CI gate now requires the localhost disconnect and health regression.

Day 7A owner review added a durable authorization journal, a separate second-run
approval, an explicit standard processing tier, free-quota preflight and a
one-shot live procedure. Live execution and scientific release gates remain blocked.

Owner review reverified both locked profiles. Lightweight: 147 passed and 44
skipped. Full CPU: 308 passed and zero skipped. The complete synthetic replay
bundle is tracked under `eval/artifacts/day07a-review/`.

Day 7A independent review follow-up added fatal academic termination,
durable per-attempt audit and separate independent citation verification.
The Day 7B input-token bound and account-specific rate remain unverified.

Independent review reverified 148 lightweight tests with 51 skips and
324 full-profile tests with zero skips. The previous development scores
remain archived, and the revised provenance bundle is tracked separately.

Day 7B prepares the $5 planning grant on merged Day 7A baseline
`cd36dd58d1160e9912026df9510ae917a2fb0b1e`. The live entry point remains
blocked pending authoritative input billing evidence, project verification,
the pinned MiniLM cache and owner authorization. See the
[operator checklist](docs/RELEASE_GATE.md#run-1-authorization-checklist).

Day 7B authorized preflight succeeded for exact OpenAI model metadata, the
free OpenAlex quota and pinned pretrained MiniLM CPU/Chroma inference.
[Measured preflight evidence](docs/demo/day-07b/PREFLIGHT.md) records the
requests and remaining billing blocker. No live research ran.

The owner accepted residual billing-estimate uncertainty for controlled
Day 7B experiments. The local authorization implementation keeps that
acceptance distinct from independent billing verification and from
generation permission. No live run is authorized by this milestone.

Day 7C investigates the first live failure and hardens retrieval eligibility,
sanitized tool diagnostics and OpenAlex request accounting offline. The
original grant remains suspended. See the [Run 1 postmortem](docs/demo/day-07b/RUN1_POSTMORTEM.md).

Day 7D records dashboard aggregate consistency for the failed Run 1 and
prepares one separately gated Run 1B post-fix validation. The original
journal and estimated reservation remain intact. No live recovery was
authorized or attempted.

Day 7E prepares evidence-first academic orchestration and independent
scientific validation offline. Both earlier live runs had zero supported
conclusions. The release gate remains closed and Day 8 has not begun.

Day 7F-A adds an offline-tested prospective authorization path for three
individually approved scientific experiments. The historical reservations and
audit remain intact. The new USD 50 application estimated ceiling is a planning
term. Production provisioning and all three experiments remain pending.

Day 7H investigates Experiment A's appropriate abstention and adds an
opt-in offline policy for intent-aware discovery and retrieval novelty.
The frozen academic execution path and consumed A slot remain in place.
[Design and constructed comparison](docs/demo/day-07h/SCIENTIFIC_DISCOVERY_DESIGN.md)

Day 7J adds offline opt-in preservation of one eligible provider-ranked
candidate per original-publication selection window. The frozen Day 7I
development replay and graph validation are recorded in the
[rank preservation design](docs/demo/day-07j/RANK_PRESERVATION.md).

Day 7K-A adds the offline local-PDF and page-aware evidence foundation.
The [implementation and constructed comparison](docs/demo/day-07k/FULL_TEXT_EVIDENCE_DESIGN.md)
preserve the abstract-only default. The separate acquisition preflight is
a proposal for future approval.

Day 7K-C connects authorized fictional local PDFs to the offline
evidence-first graph. The controlled comparison covers abstract sufficiency,
a method detail recovered from a physical PDF page and priority abstention.
Autonomous acquisition and production activation remain deferred.

Day 7M-1 closes historical resource recovery by owner decision and adds a
separate offline-tested prospective authorization epoch. Scientific readiness,
production provisioning and per-slot generation remain blocked pending
independent review and separate authorization.
[Historical closure and prospective controls](docs/demo/day-07m/PROSPECTIVE_EPOCH.md)

Day 7M-2 connects the authorized academic service and v2 epoch to the
existing scientific discovery and local mixed-evidence graph in offline
fixtures. The real-document parser, rights approvals and production gate
remain pending.
[Controlled academic workflow](docs/demo/day-07m/ACADEMIC_MIXED_EVIDENCE.md)

Day 7M-3B binds the mixed-evidence fixture service to a fixed fictional MCP
stdio peer with durable mock HTTP accounting. Shareable artifacts omit the
authoritative accounting path. The isolated PDF worker candidate passed the
combined fictional checks on local WSL2. Production PDF admission remains
blocked pending independent review and owner authorization.
[Parser worker readiness](docs/demo/day-07m/PDF_WORKER_READINESS.md)

Day 7M-3D adds durable ownership of unresolved transient units and a
separate bounded host acquisition service. The deployment acceptance
procedure verifies the required standard and target-host inventories.
Production PDF readiness remains blocked.
[Lifecycle and target-host acceptance](docs/demo/day-07m/PDF_WORKER_READINESS.md#day-7m-3d-lifecycle-and-target-host-acceptance)

Day 7M-5A reproduced and corrected the shared epoch CLI success check on
merged PR #21. The proposed next scientific route is abstract-only and
requires independent review plus explicit owner authorization for scope,
provisioning and each generation. The mixed-evidence branch remains paused
and production PDF readiness remains blocked.

Day 8A adds offline-only retrieval schema constraints and one bounded
argument correction. See the [fictional evaluation and limits](docs/demo/day-08a/AGENT_RELIABILITY.md).

### Day 8B offline retrieval efficiency

Implemented bounded model retrieval reuse and evidence novelty in an explicitly enabled fictional abstract graph. The scripted comparison removes one physical query in each scenario while retaining logical charges and report outcomes. Ready for independent review after local checks. Historical Day 8A storage failure causes remain unresolved.

## Day 9 · Full-text Deep Review

The [Windows preview](live_review/README.md) adds typed questions, selectable
disciplines, authorisation-gated local PDF parsing and licensed article retrieval.
A [live walkthrough](docs/demo/full-text-review/README.md) traces a public
question to citations and records retrieval failures. The main offline research
benchmarks and the production PDF worker gate remain separate.
