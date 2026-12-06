# Proposed lawful full-text feasibility preflight

This protocol is a design for separate owner authorization. Before execution,
verify the exact approved implementation, source eligibility, use permission,
egress enforcement, private retention and request budget. The Day 7K-A
implementation has an offline resolver interface and preflight host and peer
checks. It contains no live acquisition transport.

## Inputs and limits

Start with at most two eligible selected papers from normal academic
discovery. Preserve their public query and ranking provenance. Record the
unresolved required objective and why abstract-only evidence is insufficient
before considering full text. Keep independently chosen evaluator references
in a separate private ledger. Their locations, answers and files never seed
autonomous discovery or its corpus.

| Control | Proposed initial bound |
| --- | --- |
| Paper candidates | 2 normally discovered, selected and eligible papers |
| HTTP attempts | 2 total, charged before dispatch regardless of outcome |
| PDF downloads | At most 2, one per selected candidate |
| Hosts | Owner-approved exact host names, empty allowlist until approved |
| Request | HTTPS GET only, 30 seconds including connection and streaming |
| Redirects and retries | None; stop on redirect or connection validation failure |
| Response | HTTP 200 and `application/pdf`; check declared length, enforce actual streaming limit and verify PDF header |
| Bytes | 10 MiB per PDF, 20 MiB cumulative |
| Parse | 30 physical pages, 100,000 code points, 30 seconds per PDF |
| Artifacts | New private operator directory, permissions 0700/0600; agreed retention and deletion deadline before execution |

A future implementation must validate every DNS A/AAAA result and the actual
connection peer, pin the verified resolution for the connection, verify TLS
and the approved hostname, and prevent proxy or redirect paths from bypassing
destination controls. Reject loopback, private, link-local, multicast,
reserved and other non-public addresses before a request or whenever a peer
mismatch occurs. Disable automatic redirects, retries, ambient proxies and
credentials. Never forward cookies or authorization across domains. A
separately controlled proxy requires equivalent end-to-end destination
guarantees. Enforce streaming quotas even when length is missing or false,
and reject ambiguous or transformed content encodings. Stop on denied rights,
authentication, paywalls or uncertain provenance. Do not follow in-document
links, execute active content, extract attachments or treat document text as
instructions. Offline URL and peer tests check policy decisions; live safety
depends on enforcing them before sending a request with a real transport.

## Decision record

1. Discover papers, preserve relevant provider-ranked candidates, index
   abstracts and retrieve abstract evidence. Assess unresolved required
   objectives.
2. For each chosen eligible paper, record location provenance and distinguish
   bibliographic OA, location availability, actual authorization, usage,
   license and redistribution. A URL alone establishes none of these rights.
3. If explicitly authorized, acquire the document under the agreed bounds.
   Record started and completed attempts, actual bytes and elapsed time,
   status, and sanitized provenance. Hash original bytes and extracted text
   separately. Parse in an isolated worker and record empty or failed pages.
4. Index the successful current version in a temporary store. Retrieve
   additional evidence and verify exact page-local offsets, both content
   hashes and scope. Compare the additional evidence with the abstract-only
   snapshot before synthesis and verification.
5. Independently judge whether the additional evidence establishes the
   required claim or needs complementary sources. Record acquisition,
   extraction, retrieval and scientific sufficiency separately, preserving
   abstention where warranted. Retain permitted artifacts privately under
   the approved policy and report aggregate outcomes for review.

The proposed bounds authorize no downloads or production activation.
