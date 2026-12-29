"""Recheck publication references and any supplied original PDFs without starting Codex."""

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

import httpx

from . import deep, open_text, pdf_extract
from .broad import BroadCatalog
from .engine import REVIEW_LIMIT, verify
from .literature import BASE, Record, record


def _pdf_sources(rows: list[dict], paths: list[Path] | tuple[Path, ...]) -> dict[str, Record]:
    """Read only files explicitly supplied on the command line, never paths from an export."""
    if len(paths) > deep.MAX_FILES or len(rows) > deep.MAX_FILES:
        raise ValueError("Too many PDF files")
    wanted = set()
    for row in rows:
        digest = row.get("document_sha256", "")
        if (not re.fullmatch(r"[a-f0-9]{64}", digest) or row["uid"] != "pdf:" + digest
                or row.get("location") != "上传 PDF" or not re.fullmatch(r"p\. [1-9][0-9]?", row.get("locator", ""))):
            raise ValueError("Invalid PDF citation")
        wanted.add(digest)
    papers = {}
    total = 0
    for path in paths:
        if not path.is_file():
            raise ValueError("Supply a local file with --pdf")
        with path.open("rb") as fp:
            raw = fp.read(pdf_extract.MAX_BYTES + 1)
        total += len(raw)
        if len(raw) > pdf_extract.MAX_BYTES or total > deep.MAX_TOTAL:
            raise ValueError("PDF input exceeds the upload limit")
        digest = hashlib.sha256(raw).hexdigest()
        if digest in wanted:
            p, parts = deep.pdf_record(pdf_extract.parse_pdf(raw))
            if p.document_sha256 != digest:
                raise ValueError("PDF digest mismatch")
            p.evidence = dict(parts)
            papers[p.uid] = p
            wanted.remove(digest)
    if wanted:
        raise ValueError("Missing or changed original PDF. Supply each cited file with --pdf FILE.")
    return papers


def _full_sources(db: BroadCatalog, rows: list[dict], documents: dict) -> dict[str, str]:
    if len(rows) > deep.FULL_LIMIT or any(s.get("uid") not in db.papers for s in rows):
        raise ValueError("Invalid open full-text source set")
    broad = [db.papers[s["uid"]] for s in rows if s.get("provider") in {"Crossref", "OpenAlex"}]
    if broad:
        open_text.resolve_oa(db.client, broad, db.deadline, db.log)
    services = {}
    for row in rows:
        p = db.papers[row["uid"]]
        via = documents.get(p.uid, {}).get("via", "")
        if via not in ("", "Europe PMC XML", "NCBI BioC") or not row.get("locator"):
            raise ValueError("Invalid full-text provenance")
        result = open_text.fetch_full(db.client, p, db.deadline, db.log, preferred_via=via)
        if via and result["via"] != via:
            raise ValueError("Original full-text service unavailable. Cannot confirm the saved excerpt.")
        parts = deep.open_parts(result)
        p.evidence = dict(parts)
        p.document_sha256 = deep.digest(parts)
        services[p.uid] = result["via"]
    return services


def recheck(report: dict, pdfs: list[Path] | tuple[Path, ...] = ()) -> list[dict]:
    sources = report["sources"]
    if not isinstance(sources, list) or not 1 <= len(sources) <= REVIEW_LIMIT:
        raise ValueError("Invalid source set")
    for row in sources:
        if ((row.get("provider") == "PDF") != str(row.get("uid", "")).startswith("pdf:")
                or (row.get("provider") == "PDF") != (row.get("location") == "上传 PDF")):
            raise ValueError("Invalid PDF provenance")
    local = _pdf_sources([s for s in sources if s.get("provider") == "PDF"], pdfs)
    documents = {d["uid"]: d for d in report.get("documents", [])}
    ids = [str(row["pmid"]) for row in sources if row.get("provider", "Europe PMC") == "Europe PMC"]
    others = [row for row in sources if row.get("provider", "Europe PMC") not in ("Europe PMC", "PDF")]
    if not all(re.fullmatch(r"[1-9][0-9]{0,9}", pid) for pid in ids):
        raise ValueError("Invalid source set")
    query = "(" + " OR ".join(f"EXT_ID:{pid}" for pid in ids) + ") AND SRC:MED"
    params = {"query": query, "format": "json", "resultType": "core", "pageSize": len(ids)}
    with httpx.Client(headers={"User-Agent": "ResearchPilot-local/0.5"}) as client:
        db = BroadCatalog(client, time.monotonic()+300, print)
        db.papers.update(local)
        if ids:
            hits = json.loads(open_text._get(client, BASE + "search", db.deadline, db.log, params))
            for item in hits["resultList"]["result"]:
                p = record(item, require_abstract=False)
                if p and p.pmid in ids:
                    db.papers[p.pmid] = p
        db.refetch(others)
        services = _full_sources(db, [s for s in sources if s["location"] == "开放全文"], documents)
        body_ids = [s["pmid"] for s in report["sources"] if s["location"] == "开放正文片段"]
        terms = report.get("terms", [])
        if not isinstance(terms, list) or not all(isinstance(s, str) and 2 <= len(s) <= 60 for s in terms):
            raise ValueError("Invalid terms")
        db.supplement(body_ids, terms[:6], limit=12)
    checked = verify(report, db.papers)
    audit = []
    for saved, fresh in zip(report["sources"], checked["sources"], strict=True):
        fields = ("n", "url", "location", "quote", "used_text_sha256", "offset_in_used_text")
        if fresh["provider"] != "PDF":
            fields += ("pmid", "title", "doi")
            if "uid" in saved:
                fields += ("openalex_id",)
        if "uid" in saved:
            fields += ("uid", "provider")
        details = {}
        if fresh.get("locator"):
            fields += ("locator", "document_sha256")
            if fresh["provider"] != "PDF":
                fields += ("pmcid", "license")
            uid = fresh["uid"]
            via = services.get(uid, "PDF")
            if uid in documents:
                doc = documents[uid]
                if doc.get("sha256") != fresh["document_sha256"] or doc.get("via") != via:
                    raise ValueError(f"Source {fresh['n']} document provenance changed")
            details.update(locator=fresh["locator"], document_sha256=fresh["document_sha256"], via=via)
            if via == "PDF":
                details["scope"] = "Original PDF bytes, page and quotation only. Bibliographic metadata not verified."
        differences = [f for f in fields if saved.get(f) != fresh[f]]
        if differences:
            raise ValueError(f"Source {fresh['n']} drift: {', '.join(differences)}")
        audit.append({"uid": fresh["uid"], "provider": fresh["provider"], "doi": fresh["doi"],
                      "pmid": fresh["pmid"], "location": fresh["location"], "matched": list(fields), **details})
    return audit


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pdf", type=Path, action="append", default=[],
                        help="Original cited PDF, repeat for each upload. Never sent to a provider.")
    args = parser.parse_args()
    try:
        results = recheck(json.loads(args.report.read_text(encoding="utf-8")), args.pdf)
    except ValueError as exc:
        parser.error(str(exc))
    except (httpx.HTTPError, TimeoutError):
        parser.error("The publication service could not be reached. No audit file was produced.")
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(results, output, ensure_ascii=False, indent=2)
    print("Rechecked citation text, identifiers, positions and digests:", len(results))
