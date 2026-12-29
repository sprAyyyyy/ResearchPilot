# Full-text Deep Review

The Windows workbench accepts a public question, an optional discipline and up to three
authorised PDF files. It builds the search plan from the user's question and scope before
attaching the files to the candidate library. Select **全文深度综述** for deep mode.
The default interface is Chinese. Select **同时生成英文综述** or request English after
reading the Chinese review. Each edition has its own HTML and Markdown downloads.

## Run from source

Use Python 3.12, uv and a signed-in Codex CLI. The verified desktop CLI version was
0.180.0. From the repository root, run

```sh
uv sync --locked
uv run --locked python -m live_review.server --port 0
```

The loopback page opens in the default browser. A new question starts a real online
investigation and consumes your own model allowance. Download before exiting. At most
eight runs are kept in memory. The command above is the development entry point and
uses the installed CLI. The [personal Windows build](../distribution/README.md) fixes
the CLI path and uses the recipient's own ChatGPT login.

## Follow a citation

1. Choose automatic classification or one of 14 directions. The question and focus
   guide live retrieval, relevance screening and synthesis.
2. Inspect the search log. Biomedical studies use PubMed records from
   [Europe PMC](https://europepmc.org/RestfulWebService). Other disciplines use
   [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/)
   and [OpenAlex](https://help.openalex.org/api/authentication/). Some directions
   may also use Europe PMC for health-related topics. Some providers may reject
   anonymous queries. Up to seven discovery searches retrieve up to 200 records per
   biomedical query and the first 40 per broad query. A hit count is not a study count.
3. Read the library. Metadata-only and flagged preprint records stay out of synthesis.
   Uploads are screened using a text preview. An exact normalized title in the first
   PDF page and a matching DOI can link a PDF to an online record. Check for duplicates
   when these identifiers are missing. Up to 36 included studies reach synthesis.
4. Expand **逐篇阅读记录**. Up to 24 eligible cross-disciplinary DOIs can be checked
   for PMC records. Up to 12 licensed articles are requested from Europe PMC XML and
   [NCBI BioC](https://www.ncbi.nlm.nih.gov/research/bionlp/APIs/BioC-PMC/). Eligible
   licenses are CC BY, CC BY-SA and CC0. Retrieval is time-limited. No publisher
   crawling, paywall bypass or institution credentials are involved.
5. Read the source labels. Whole extracted text, partial text and abstract-only
   evidence are distinguished. Full-text analysis uses up to eight batches of
   56,000 extracted characters. A batch counts only after a valid selection response.
   The model returns numbered passages. The host retrieves their actual text for
   synthesis. The final writer sees selected passages, not all original files.
   Page numbers are physical PDF positions starting at 1. Online paragraph numbers
   refer to extraction order within that service's document. They may differ between
   services. A matching quotation does not prove that the conclusion is correct.

## Privacy and limits

Use only trusted, non-confidential material you may process online. The loopback server
accepts at most three PDFs, 12 MiB and 80 pages per file, 20 MiB combined, 500,000 text
characters per file. It extracts text in a separate, time- and memory-limited process
using [pypdf](https://pypi.org/project/pypdf/7.4.2/) (BSD-3-Clause). This is a personal
desktop preview. The worker is not a production sandbox. Avoid untrusted documents.
Encrypted or image-only files are rejected. No OCR or image interpretation is performed.
Table structure, mathematical notation, columns and text encoding can be lost.

The original PDF bytes stay on the local computer. **Extracted text is processed by
the online model** when you opt in. The model also receives the public question, scope,
and relevant literature. Discovery queries and public identifiers reach the selected
databases. Reports may contain sensitive text, paper titles, hashes and quotations.
Do not share raw exports or login profiles. The English edition translates the Chinese
review using the same sources, with checks on numeric tokens and citation markers.
Verify the wording independently. The deep workflow has a nominal limit of 26 model
calls and 1,080 seconds. Optional English translation has a separate budget.

## Audit a local export

The CSV covers retained records. RIS includes the accepted tiers. JSON stores the
citation ledger, query statistics, warnings, extraction coverage and event log.
Keep the original PDF separately. From a trusted local export, run

```sh
uv run --locked python -m live_review.check_export report.json checks.json --pdf paper.pdf
```

Repeat `--pdf` for additional cited uploads. Omit the flag when there are none.
The check reads cited uploads locally and re-fetches public references without a model.
For PDFs, it verifies the file hash, page, excerpt and position. It cannot validate
a document's authorship. A changed text or unavailable original service can prevent
verification. Use a fresh output path each time. To repeat a review containing uploads,
start a new question with those files. For a public-only run, use
`python -m live_review.refresh report.json new-directory` to repeat its search plan.
