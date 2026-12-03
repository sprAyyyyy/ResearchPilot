# Decision log (proposed until owner approval)

- D001: 14 calendar days; one week MVP; second week reliability/evaluation; no multi-agent requirement.
- D002: General research interface, initial demo topics AI/IR and computational life science; not clinical recommendations.
- D003: OpenAlex primary; Europe PMC optional second provider; no scraping paywalls. OpenAlex API key/free budget varies; use caching and inspect current limits. Abstract-first; licensed full-text only as optional extension.
- D004: Explicit LangGraph state graph with bounded tool-calling investigator; one agent initially. Deterministic provenance checks separate from probabilistic support judgments.
- D005: Hosted model via configurable model adapter by default, Ollama optional if tool-calling/structured output pass. No model hardcode; no private text to hosted model without opt-in. Live provider costs capped by owner; suggested total experiment budget $20, not an estimate or automatic spend.
- D006: Chroma dense retrieval; BM25 + RRF and optional cross-encoder in week 2; keep corpus small. SQLite for run state/cache. Streamlit + FastAPI, Docker at release.
- D007: MCP SDK official v2 stable as of checked documentation; choose tested compatible locked version with LangChain; use official client wrapper if adapter incompatibility arises. Keep direct provider and MCP paths distinct in traces; do not falsely label direct calls MCP.
- D008: No reuse of proprietary training source. Repository private until review was originally proposed; owner explicitly superseded this visibility proposal on 2026-12-03: keep ResearchPilot public and upload Phase 0 documents. MIT for original code only if owner agrees; separate data/source licenses. Continue license, privacy and secrets checks before every commit.
- D009: Freeze dev/test cases and baselines prospectively; public metadata and licensed evidence only; raw test content not used in prompt tuning.
