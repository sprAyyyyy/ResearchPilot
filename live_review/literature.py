"""Europe PMC abstracts and licensed PMC BioC text. No provider-supplied URLs."""
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import quote as escape_id

import httpx

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
BIOC = "https://www.ncbi.nlm.nih.gov/research/bionlp/RESTful/pmcoa.cgi/BioC_json/"
LICENSES = {"cc by", "cc0", "cc by-sa"}


def clean(text: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]{1,200}>", " ", text)).split())


def valid_query(query: str) -> bool:
    if not isinstance(query, str) or not 3 <= len(query) <= 320:
        return False
    if not re.fullmatch(r"""[A-Za-z0-9() _:,.'"/+-]+""", query):
        return False
    if query.count('"') % 2 or query.count("(") != query.count(")") or query.count("(") > 12:
        return False
    return ":" not in query.replace("TITLE_ABS:", "").replace("TITLE:", "")


@dataclass
class Record:
    pmid: str
    pmcid: str
    doi: str
    title: str
    authors: str
    journal: str
    year: str
    abstract: str
    license: str
    body: str = ""
    author_names: tuple[str, ...] = ()
    provider: str = "Europe PMC"
    openalex_id: str = ""
    work_type: str = ""
    document_sha256: str = ""
    evidence: dict[str, str] = field(default_factory=dict)
    fragments: list[tuple[str, str]] = field(default_factory=list)
    reading: str = ""

    @property
    def uid(self) -> str:
        if self.provider == "PDF":
            return "pdf:" + self.document_sha256
        return self.pmid or self.openalex_id or ("doi:" + self.doi)

    def article_url(self) -> str:
        if (self.provider == "Crossref" and re.fullmatch(r"10\.\d{4,9}/[^\s\\]+", self.doi)
                and not {".", ".."} & set(self.doi.split("/"))):
            return "https://doi.org/" + escape_id(self.doi, safe="/")
        if self.provider == "OpenAlex" and re.fullmatch(r"W[1-9][0-9]{0,18}", self.openalex_id):
            return "https://openalex.org/" + self.openalex_id
        if self.provider == "Europe PMC" and re.fullmatch(r"[1-9][0-9]{0,9}", self.pmid):
            return f"https://pubmed.ncbi.nlm.nih.gov/{self.pmid}/"
        raise ValueError("Invalid article identifier")

    def reference(self, quote: str, locator: str = "") -> dict:
        quote = " ".join(quote.split())
        han = bool(locator and re.search(r"[\u3400-\u9fff]{3}", quote))
        if not (3 <= len(quote.split()) <= 22 or (han and 6 <= len(quote) <= 45)) or len(quote) > 250 or " […] " in quote:
            raise ValueError("引文长度超出范围或跨越片段")
        if locator:
            if (locator not in self.evidence or not re.fullmatch(r"[a-f0-9]{64}", self.document_sha256)
                    or (self.provider != "PDF" and not re.fullmatch(r"PMC[1-9][0-9]{0,9}", self.pmcid))):
                raise ValueError("缺少可复核的正文来源")
            choices = [("上传 PDF" if self.provider == "PDF" else "开放全文", self.evidence[locator])]
        else:
            if self.provider == "PDF":
                raise ValueError("PDF 引文缺少页码")
            choices = [("摘要", self.abstract), ("开放正文片段", self.body)]
        for location, source in choices:
            start = source.find(quote)
            if start < 0:
                continue
            url = "" if self.provider == "PDF" else self.article_url()
            if location == "开放全文":
                url = f"https://pmc.ncbi.nlm.nih.gov/articles/{self.pmcid}/"
            if location == "开放正文片段":
                if self.provider != "Europe PMC" or not re.fullmatch(r"PMC[0-9]{1,10}", self.pmcid):
                    raise ValueError("Invalid full text source")
                url = f"https://pmc.ncbi.nlm.nih.gov/articles/{self.pmcid}/"
            return {
                "uid": self.uid, "provider": self.provider, "openalex_id": self.openalex_id,
                "work_type": self.work_type,
                "pmid": self.pmid, "pmcid": self.pmcid, "doi": self.doi, "url": url,
                "title": self.title, "authors": self.authors, "year": self.year,
                "journal": self.journal, "quote": quote, "location": location,
                "offset_in_used_text": start, "license": self.license,
                "used_text_sha256": hashlib.sha256(source.encode()).hexdigest(),
                **({"locator": locator, "document_sha256": self.document_sha256} if locator else {}),
            }
        raise ValueError("引文与获取的原文不一致")


def record(item: dict, *, require_abstract: bool = True) -> Record | None:
    pmid = str(item.get("pmid") or "")
    pmcid = str(item.get("pmcid") or "")
    if not re.fullmatch(r"[1-9][0-9]{0,9}", pmid) or item.get("source") != "MED":
        return None
    types = (item.get("pubTypeList") or {}).get("pubType", [])
    if any("retract" in str(t).lower() for t in types):
        return None
    title, abstract = clean(item.get("title") or ""), clean(item.get("abstractText") or "")
    if not title or (require_abstract and len(abstract) < 80) or title.lower().startswith(("retracted", "retraction")):
        return None
    journal = (item.get("journalInfo") or {}).get("journal") or {}
    authors = (item.get("authorList") or {}).get("author", [])
    names = []
    for person in authors[:300]:
        if not isinstance(person, dict):
            continue
        surname = person.get("lastName")
        given = person.get("firstName") or person.get("initials")
        name = f"{surname}, {given}" if surname and given else surname or person.get("fullName")
        if name:
            names.append(clean(str(name))[:180])
    return Record(
        pmid, pmcid if re.fullmatch(r"PMC[0-9]{1,10}", pmcid) else "",
        (item.get("doi") or "").strip().lower()[:180], title[:450],
        (item.get("authorString") or "")[:2400], journal.get("title") or item.get("journalTitle") or "",
        str(item.get("pubYear") or ""), abstract[:4000], (item.get("license") or "").lower(),
        author_names=tuple(names),
    )


def body_passages(raw: bytes, pmcid: str, terms: list[str]) -> str:
    collections = json.loads(raw)
    documents = [doc for c in collections for doc in c["documents"]]
    if len(documents) != 1 or documents[0]["id"] != pmcid:
        return ""
    passages = []
    for element in documents[0]["passages"]:
        meta = element["infons"]
        if meta.get("section_type") in {"REF", "ABSTRACT", "TITLE", "ACK_FUND", "AUTH_CONT"}:
            continue
        line = " ".join(element.get("text", "").split())
        if len(line) < 16:
            continue
        matches = [line.casefold().find(t.casefold()) for t in terms]
        found = [m for m in matches if m >= 0]
        if found:
            anchor = found[0]
            score = sum(len(terms)-i for i, pos in enumerate(matches) if pos >= 0)
            passages.append((-score, line[max(0, anchor-300):anchor+490]))
    return " […] ".join(dict.fromkeys(line for _, line in sorted(passages, key=lambda row:row[0])))[:2600]


class EuropePMC:
    def __init__(self, client: httpx.Client, deadline: float, log):
        self.client, self.deadline, self.log = client, deadline, log
        self.queries: list[dict] = []
        self.papers: dict[str, Record] = {}
        self.seen_dois: set[str] = set()
        self.opened: set[str] = set()

    def get(self, path, params, limit):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        if path == "search":
            url = BASE + path
        elif re.fullmatch(r"PMC[0-9]{1,10}", path):
            url = BIOC + path + "/unicode"
        else:
            raise ValueError("Invalid literature endpoint")
        with self.client.stream("GET", url, params=params, timeout=min(14, remaining),
                                follow_redirects=False) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes(65536):
                if time.monotonic() > self.deadline:
                    raise TimeoutError
                if len(body) + len(chunk) > limit:
                    raise ValueError("记录超过读取上限")
                body.extend(chunk)
            return bytes(body)

    def supplement(self, pmids: list[str], terms: list[str], *, limit: int = 5):
        for pmid in pmids:
            paper = self.papers.get(pmid)
            if not paper or not paper.pmcid or paper.license not in LICENSES:
                continue
            if pmid in self.opened or len(self.opened) >= limit:
                continue
            self.opened.add(pmid)
            time.sleep(0.35)
            try:
                raw = self.get(paper.pmcid, None, 4_000_000)
                paper.body = body_passages(raw, paper.pmcid, terms)
                result = "提取到相关段落" if paper.body else "未定位可用段落，仅采用摘要"
                self.log(f"{paper.pmcid} · {result}")
            except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as exc:
                self.log(f"{paper.pmcid} · 正文暂不可用（{type(exc).__name__}），仅采用摘要")
