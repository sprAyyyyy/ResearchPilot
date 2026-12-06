# Day 7K-A traceable local full-text evidence

The merged baseline is `6b2ec0da88cd0e56e75789b3dba60fe49f00bd38`.
Day 7I found the target at provider rank one in all six observed conditions.
Day 7J increased full-pool target selection recall from 3/6 to 6/6 and indexed
the target first in all six protected graph replays. Day 7H and Day 7J each
retrieved the target abstract in all six with FakeEmbedding. All reports were
partial and emitted zero supported findings. The abstract described the use
of the method. Exact algorithmic detail and scientific priority still
required evidence. The six replay conditions shared one exposed question.

## Implemented offline path

The operator parses an explicitly nominated PDF in a trusted local directory,
then supplies an association between the original byte digest, canonical paper
ID, corpus, title, available DOI and logical document slot. The association is
an operator attestation. It does not derive authorship, authenticity or rights
from PDF metadata. The store requires an existing, eligible indexed abstract.
Only the offline index accepts the attachment. The abstract continues to
supply the parent bibliographic record, scope and retraction status.

`FullTextAccess` keeps bibliographic OA, location availability, authorization,
use, redistribution and license separate. The authorization basis distinguishes
express permission for open full text, authorized local import, unknown and
restricted access. Explicit authorization and permitted use are required for
import. Unknown redistribution and license information remain unknown. A
landing-page URL or OA flag alone supplies neither a PDF nor usage permission.

The environment supplied Poppler `pdfinfo` and `pdftotext` 25.03.0 plus Linux
`prlimit`. No cached pypdf dependency was available. The optional path uses
these system executables directly and adds no Python dependency or lockfile
change. `pdfinfo` checks encryption and physical page count. `pdftotext`
produces UTF-8 LF text in physical page order, split at its form-feed delimiters.
Each page keeps its text exactly as extracted after delimiter removal, including
whitespace. Empty pages remain in the parse record and are omitted from the
vector index. All-empty or image-only documents have a controlled insufficient
text status. Malformed, encrypted and failed parses reject the whole revision.

The parser reads a regular named file without following a final symlink in an
operator-owned directory. It copies at most 10 MiB of input and passes the same
bytes to both subprocesses. It caps physical pages at 30, extracted Unicode
code points at 100,000, and cumulative parse time at 30 seconds. Linux subprocess
limits cap the parser address space at 512 MiB, cap output files before Python
loads them, and disable core dumps. Timeouts kill the directly launched process.
The native parser still has a residual attack surface, and its accounting does
not prove complete isolation against malformed files. Future untrusted
network inputs require a separately sandboxed parser with egress disabled.
Reading order and equation, table or figure extraction are not guaranteed.
There is no OCR, active content evaluation or attachment extraction.

## Identity, coexistence and validation

An explicit `full_text=True` option uses a fresh manifest v3 directory and a
separate `rp-v2-` Chroma collection identity. An existing manifest v2 index
is rejected in this mode. By default, the storage path uses the original v2
manifest and `rp-v1-` identity. Existing abstract document IDs, chunk IDs,
evidence IDs and abstract JSON record fields are preserved.

A logical PDF slot groups one atomic publication of all its physical pages
and chunks. Each usable page has its own stable source document ID, derived
from the paper ID, slot, original PDF hash, extracted document hash, parser
and normalization versions, and physical page number. Page text SHA-256,
parser name/version, source location, import time, license and access basis
remain traceable. The document extraction hash covers the full ordered page
text sequence, joined with the reserved form-feed marker. The PDF byte hash
and extracted content hashes have separate meanings. No section name is
inferred. Page 2 means physical PDF page 2. It does not identify any printed
page number.

The active embedding tokenizer and existing chunker produce exact page-local,
half-open Unicode slices. The cumulative cap is 256 chunks per PDF, with at
most two attached PDFs per indexed paper. Each excerpt records its paper,
page document, chunk and content hashes. Retrieval filters vectors by the
active SQLite manifest, then validates the returned vector metadata. Evidence
validation reconstructs the current page source and exact span and checks
corpus, access, location, revision, hashes and source eligibility. It verifies
the recorded original PDF digest against the manifest. It does not reread
original bytes for every citation.

A repeated import of the same revision preserves IDs. A changed slot publishes
new vectors before replacing the complete SQLite manifest in one transaction.
Failed publication leaves the old revision current. Orphan vectors from a
failed upsert remain outside the active retrieval set. Pruning runs after
publication under a fresh manifest lock. Changing one PDF slot leaves other
slots and the abstract current. Explicit quarantine or retraction blocks
every document and prevents re-import in the same offline index. Corpus
provenance is checked independently of the full-text label.

## Graph and application boundary

The existing tool registry accepts abstract or synthetic result labels,
the graph reconstructs the expected abstract during evidence verification,
and the application ledger uses one bibliographic reference per paper with a
single access label. Full graph wiring requires coordinated changes to those
interfaces and to the final report's handling of mixed access evidence. This
pass leaves those paths abstract-only. It provides the offline storage and
exact-document validation foundation and a constructed comparison that sends
only the validated retrieved snapshot to the existing assessor adapter. No
autonomous acquisition trigger, new source slot, production budget or
external model call was added. The comparison counts one retrieval against
the existing logical tool budget per run.

## Constructed offline comparison

Original fictional PDFs are generated in tests and parsed as PDF. Labels live
in the tests. All six runs use temporary Chroma and FakeEmbedding, with one
logical tool attempt each. No pretrained cache recovery was attempted.

| Case | Mode | Indexed source documents | Physical pages extracted | Chunks and accepted excerpts | Valid page-aware excerpts | Exact spans validated | Required-evidence recall | Scripted accurate / supported | Correct abstention | Local ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | ---: |
| Method | Abstract | 1 | 0 | 1 | 0 | 1/1 | 0/1 | — / 0 | Yes | 135.58 |
| Method | With PDF | 3 | 2 | 3 | 2 | 3/3 | 1/1 | 1/1 | — | 355.19 |
| Priority | Abstract | 1 | 0 | 1 | 0 | 1/1 | — | — / 0 | Yes | 117.81 |
| Priority | With PDF | 3 | 2 | 3 | 2 | 3/3 | — | — / 0 | Yes | 294.24 |
| Irrelevant | Abstract | 1 | 0 | 1 | 0 | 1/1 | — | — / 0 | Yes | 32.71 |
| Irrelevant | With PDF | 3 | 2 | 3 | 2 | 3/3 | — | — / 0 | Yes | 229.17 |

One PDF counts as two page-source documents in these examples. All page-aware
citations passed exact validation (6/6 across PDF configurations). Every
proposed span passed in its unaltered condition; regressions reject altered
locators and spans. The scripted method claim used the physical page 2 excerpt
about the earlier checksum. The same page contained instruction-like text;
it was passed as untrusted source text and triggered no execution. The
priority and irrelevant cases have no positive required-evidence label.
The latency values are from one local run and include setup, indexing,
retrieval and scripted assessment. These are integrity and scripted
coverage results, with no claim of independent scientific correctness.

In the two-page method fixture without instruction-like text, the accepted
methods excerpt occupies physical page 2, Unicode offsets `[0, 76)`,
including its two trailing LF characters. The original PDF SHA-256 is
`5d5803f1d670cd7ce86087a153a6c47e9cd0c2013cf556c234412cbc424ffd7c`
and the page text SHA-256 is
`eb5fb1633f7533b70d97092a7d5f8c25675ba13b39792c945b328e0d9550acfb`.

## Verification

Offline locked sync and Ruff exited zero for both profiles. The local
lightweight suite passed 219 tests with 98 skips. The full CPU profile passed
467 tests with zero skips and retained all 445 baseline test identities. The
repository XML gate passed. The focused parser, document and evidence tests
passed 22 with zero skips while requiring the installed PDF parser. The
frozen synthetic evaluation exited zero with 20 inventory cases, 5 attempted,
15 excluded, 0 failures and 0 external provider attempts.

Day 7 scientific acceptance remains incomplete. Release requires independent
claim-specific evidence review, complete mixed-source graph integration,
and any separately authorized acquisition feasibility check.

The repository records USD 8.658048 in historical estimated reservations
against a USD 50.00 ceiling, leaving USD 41.341952. It records A as consumed,
B and C as unadmitted and unauthorized, and the blind question as unbound.
The authoritative journal and archive were unavailable in the recent
diagnostic executor. This offline task neither inspected nor recovered them.
No production authorization, index or cache was changed.

### PR #17 retraction and hosted PDF verification

On the reviewed implementation, a confirmed retraction with a changed
abstract entered vector publication before committing quarantine. Injecting a
publication failure reproduced retrieval of the previously indexed abstract
and PDF excerpts. Manifest v3 now validates the record's canonical identity and
corpus provenance, then commits the quarantine row and deletion of attached PDF
manifests in a single SQLite transaction before vector work. Both evidence
classes become ineligible. Later cached observations cannot publish a revision
or re-enable full-text import. Vector cleanup is attempted after commit. Cleanup
errors still propagate, and stale vectors cannot pass retrieval or validation.
A failing authoritative transaction propagates its SQLite error and rolls back
the invalidation. Ordinary PDF revision failure still retains the prior valid
revision. Failure-injection regressions exercise retrieval and validation,
cleanup failure, reopen, later cached metadata, re-import and source isolation.

The full GitHub-hosted profile installs Ubuntu's signed `poppler-utils` and
`util-linux` packages using the runner's official repositories. It verifies the
three absolute executable paths and records the Ubuntu and runner image,
package versions, and all three tool versions. Package versions may vary with
official repository updates. The full test step requires the actual local
parser; the lightweight suite keeps it optional. Local verification reused
`pdfinfo` and `pdftotext` 25.03.0 and `prlimit` 2.41.5, with no package
installation. The offline comparisons use actual Poppler and Chroma,
FakeEmbedding and scripted semantic judgments.

The parser keeps its existing resource limits. The subprocess limits
address space, time, outputs and core dumps; isolation does not provide a
separate kernel or a complete operating-system sandbox for hostile PDFs.
