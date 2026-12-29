"""Offline exports of a single live review. No remote resources or executable markup."""

import csv
import io
import re
from collections import Counter
from collections.abc import Iterator
from html import escape
from urllib.parse import quote


_INCLUDED = {"direct": "直接证据", "related": "相关文献", "background": "背景文献"}
_TIERS = {**_INCLUDED, "exclude": "排除", "pending": "待复核"}
_STATUS = {"complete": "已生成综述", "partial": "部分完成", "insufficient": "证据不足"}
_RIS_TYPES = {
    "journal-article": "JOUR", "article": "JOUR", "review": "JOUR", "book": "BOOK",
    "monograph": "BOOK", "edited-book": "EDBOOK", "book-chapter": "CHAP",
    "proceedings-article": "CPAPER", "proceedings": "CONF", "dissertation": "THES",
    "report": "RPRT", "dataset": "DATA", "standard": "STAND",
}
_LIMIT = (
    "本报告依据下列检索式和所列文献片段生成。检索结果可能重叠，命中数不代表独立研究数。"
    "摘要或正文片段可能省略关键条件。原文摘录用于核对出处，结论仍需结合研究设计和适用范围判断。"
    "研究建议有待验证，不能替代实验结果或临床决策。"
)
_LIBRARY_NOTE = "下表列出所有纳入文献。完整筛选记录（含排除和待复核）可在工作台下载 CSV。"

# Only static interface labels are translated here. Never rewrite the rendered
# document, since quotations, titles and search terms must keep their wording.
_EN = {
    "文献综述": "Literature review", "文献研究报告": "Research report",
    "研究方向": "Discipline", "细分方向": "Focus", "检索来源": "Databases",
    "研究问题": "Research question", "摘要": "Abstract", "检索与筛选": "Search and screening",
    "来源与证据": "Sources and evidence", "解读": "Interpretation", "纳入文献": "Included studies",
    "检索附录": "Search log", "解读边界": "Limitations", "（待验证）": "(Requires verification)",
    "未提供题名": "Untitled", "没有可供核对的来源。": "No sources are available for verification.",
    "本次未纳入文献。": "No studies were included.", "未引用": "Not cited",
    "直接证据": "Direct evidence", "相关文献": "Related studies", "背景文献": "Background",
    "排除": "Excluded", "待复核": "Pending review", "文献整理": "Literature search",
    "已生成综述": "Review complete", "部分完成": "Partial review", "证据不足": "Insufficient evidence",
    "开放正文片段": "Open full-text excerpt", "仅题录": "Metadata only",
    "上传 PDF": "Uploaded PDF", "开放全文": "Open full text",
    "部分正文": "Partial text", "未采用正文": "Full text not used",
    "全文阅读范围": "Full-text coverage", "查看阅读范围": "View coverage",
    "未确认可用的 PMC 全文与许可，仅使用摘要": "Eligible PMC text or license unavailable. Abstract only.",
    "未通过相关性初筛，未用于综述": "Excluded during relevance screening.",
    "预算已用完或正文阅读结果未通过校验": "Processing limit reached or text review failed validation.",
    "本次未提取到与研究问题相关的正文证据": "No relevant evidence was extracted from the text.",
    "仅读取部分文本，或存在无法提取文字的页面": "Some text was not reviewed or some pages had no extractable text.",
    "达到正文检索上限，仅使用摘要": "Full-text retrieval limit reached. Abstract only.",
    "获取超时，仅使用摘要": "Retrieval timed out. Abstract only.",
    "摘要和正文片段": "Abstract and open full-text excerpt",
    "仅摘要，未获取匹配正文": "Abstract only, no matching full-text excerpt retrieved",
    _LIBRARY_NOTE: "The table lists all included works. Download the CSV in ResearchPilot for the "
                   "complete screening record, including excluded works and records pending review.",
    _LIMIT: "Searches may overlap, so the number of hits may exceed the number of distinct studies. "
            "Abstracts and excerpts may omit important conditions. Check each interpretation against "
            "the original study design and scope. Research recommendations require validation and "
            "cannot replace experimental results or clinical judgment.",
}


def _text(value: object) -> str:
    value = " ".join(str(value).split()) if value is not None else ""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", value)


def _h(value: object) -> str:
    return escape(_text(value))


def _md(value: object) -> str:
    # Escape markup and automatic URL/email link triggers in untrusted text.
    text = escape(_text(value), quote=False)
    text = re.sub(r"([\\`*_{}\[\]#!|~$])", r"\\\1", text)
    text = re.sub(r"^([-+=])", r"\\\1", text)
    text = re.sub(r"(?i)\bwww\.", "www&#46;", text)
    text = re.sub(r"^(\d+)([.)])(?= )", r"\1\\\2", text)
    return re.sub(r":(?=//)", "&#58;", text).replace("@", "&#64;")


def _pubmed(row: dict) -> str:
    pmid = _text(row.get("pmid"))
    return f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if re.fullmatch(r"[1-9][0-9]{0,9}", pmid) else ""


def _record(row: dict) -> tuple[str, str, str]:
    """Derive database, identifier and canonical link from validated metadata."""
    provider = _text(row.get("provider"))
    work = _text(row.get("openalex_id"))
    doi = _text(row.get("doi"))
    uid = _text(row.get("uid"))
    if provider == "PDF" and re.fullmatch(r"pdf:[0-9a-f]{64}", uid):
        # The byte digest identifies a local upload. Never use an embedded URL.
        return provider, uid, ""
    if not provider and _pubmed(row):
        # Earlier downloads carried a PMID and no provider label.
        provider = "PubMed"
    if provider in {"Europe PMC", "PubMed"} and (url := _pubmed(row)):
        return provider, _text(row["pmid"]), url
    if provider == "OpenAlex" and re.fullmatch(r"W[1-9][0-9]{0,18}", work):
        return provider, work, "https://openalex.org/" + work
    if (provider == "Crossref" and re.fullmatch(r"10\.[0-9]{4,9}/[^\s\\]+", doi)
            and not {"", ".", ".."}.intersection(doi.split("/"))):
        return provider, doi, "https://doi.org/" + quote(doi, safe="/")
    return provider, "", ""


def _link(source: dict) -> str:
    # A biomedical reference may link to an exact match in the open full text.
    provider, identifier, link = _record(source)
    url = source.get("url")
    pmcid = _text(source.get("pmcid"))
    if (provider in {"Europe PMC", "PubMed", "Crossref", "OpenAlex"}
            and (provider in {"Europe PMC", "PubMed"} or source.get("location") == "开放全文")
            and identifier and re.fullmatch(r"PMC[1-9][0-9]{0,9}", pmcid)
            and url == f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"):
        return url
    if provider in {"Europe PMC", "PubMed"} and identifier:
        if url == f"https://europepmc.org/article/MED/{identifier}":
            return url
    return link


def _context(report: dict, english: bool) -> list[tuple[str, str]]:
    return [(_EN[label] if english else label, _text(report[key])) for key, label in
            (("discipline_label", "研究方向"), ("focus", "细分方向"), ("index", "检索来源"))
            if report.get(key)]


def _tier(row: dict) -> str:
    return _TIERS.get(row.get("tier"), _TIERS["pending"])


def _included(report: dict) -> Iterator[dict]:
    return (row for row in report.get("library", []) if row.get("tier") in _INCLUDED)


def _coverage(report: dict, english: bool) -> list[str]:
    if "library" not in report:
        return []
    counts = Counter(_tier(row) for row in report["library"])
    totals = " · ".join(f"{_EN[tier] if english else tier} {counts[tier]}" for tier in _TIERS.values())
    status = _STATUS.get(report.get("review_status"), "文献整理")
    count = len(report["library"])
    heading = f"{_EN[status]} · Records {count}" if english else f"{status} · 文献库 {count} 篇"
    return [
        f"{heading} · {totals}",
        *filter(None, [report.get("coverage"), *report.get("warnings", [])]),
    ]


def _search_stats(search: dict, english: bool) -> str:
    result = [_text(search["provider"])] if search.get("provider") else []
    if search.get("abstract_only"):
        result.append("Records with abstracts only" if english else "限有摘要")
    if search.get("total") is not None:
        result.append(f"Hits {search['total']}" if english else f"命中 {search['total']} 条")
    if search.get("fetched") is not None:
        result.append(f"Retrieved {search['fetched']}" if english else f"取回 {search['fetched']} 条")
        if "selected" in search:
            new = len(search["selected"])
            result.append(f"New after deduplication {new}" if english else f"去重后新增 {new} 篇")
        if search.get("skipped"):
            result.append(f"Skipped {search['skipped']}" if english else f"跳过 {search['skipped']} 条")
    if search.get("truncated"):
        result.append("Results truncated" if english else "结果已截断")
    if search.get("error"):
        if english:
            code = re.search(r"HTTP\s*([1-5][0-9]{2})(?!\d)", _text(search["error"]), re.I)
            result.append("Source unavailable" + (f" (HTTP {code[1]})" if code else ""))
        else:
            result.append(f"检索未完成（{search['error']}）")
    return " · ".join(result) or ("No statistics available" if english else "无统计")


def _cell(value: object) -> str:
    # CSV quoting alone cannot suppress Excel formulas from untrusted metadata.
    text = _text(value).replace("\ufeff", "").lstrip()
    return "'" + text if text.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) else text


def library_csv(report: dict) -> str:
    """Include every screened, excluded and outstanding record with its provenance."""
    out = io.StringIO(newline="")
    out.write("\ufeff")
    writer = csv.writer(out)
    writer.writerow(["筛选分类", "筛选理由", "综述引用号", "题名", "作者", "期刊", "年份", "PMID", "PMCID",
                     "DOI", "证据范围", "检索式编号", "命中检索式", "PubMed",
                     "数据源", "记录标识", "OpenAlex ID", "文献链接", "文献类型"])
    searches = report["queries"]
    for row in report.get("library", []):
        ids = [n for n in row["queries"] if type(n) is int and 1 <= n <= len(searches)]
        provider, identifier, link = _record(row)
        fields = [
            _tier(row), row["reason"], row.get("ref"), row["title"], row.get("authors"),
            row.get("journal"), row.get("year"), row.get("pmid"), row.get("pmcid"), row.get("doi"),
            row["access"], " | ".join(map(str, ids)), " | ".join(searches[n-1]["query"] for n in ids),
            _pubmed(row), provider, identifier, row.get("openalex_id"), link, row.get("work_type"),
        ]
        writer.writerow(map(_cell, fields))
    return out.getvalue()


def _authors(row: dict) -> list[str]:
    if names := row.get("author_names"):
        return list(names)
    # Europe PMC's compact authorString uses "Family AB, Other XY.".
    names = _text(row.get("authors")).rstrip(".").split(", ")
    return [re.sub(r" ([A-Z]{1,5})$", r", \1", name) for name in names if name]


def ris(report: dict) -> str:
    """One RIS record per included work, whether cited or not."""
    lines = []
    for row in _included(report):
        provider, identifier, link = _record(row)
        fallback = "JOUR" if provider in {"PubMed", "Europe PMC"} else "GEN"
        kind = _RIS_TYPES.get(_text(row.get("work_type")).casefold(), fallback)
        lines.append("TY  - " + kind)
        fields = [
            ("TI", row["title"]), *(("AU", name) for name in _authors(row)),
            ("JF" if kind == "JOUR" else "T2", row.get("journal")),
            ("PY", row.get("year")), ("DO", row.get("doi")),
            ("DB", provider), ("AN", identifier), ("UR", link),
            ("KW", _tier(row)),
        ]
        # Keep data on a single line per field, never emit an attachment tag.
        lines.extend(f"{tag}  - {text}" for tag, value in fields if (text := _text(value)))
        lines.append("ER  -")
        lines.append("")
    return "\r\n".join(lines)


def _index(report: dict) -> dict[int, dict]:
    sources = {}
    for source in report["sources"]:
        n = source["n"]
        if type(n) is not int or n < 1 or n in sources:
            raise ValueError("Invalid or duplicate source number")
        sources[n] = source
    for section in report["sections"]:
        for point in section["points"]:
            if any(type(n) is not int or n not in sources for n in point["refs"]):
                raise ValueError("Point refers to an unknown source")
    return sources


def _library_row(row: dict, sources: dict[int, dict], english: bool) -> tuple[str, ...]:
    reference = row.get("ref")
    identity = _record(row)
    cited = type(reference) is int and bool(identity[1]) and _record(sources.get(reference, {})) == identity
    tr = _EN.__getitem__ if english else str
    label = tr(_tier(row)) + (f" [{reference}]" if cited else " · " + tr("未引用"))
    if english:
        return label, _metadata(row), _EN.get(row.get("access"), "Unspecified")
    return label, _metadata(row), row["access"], row["reason"]


def _metadata(source: dict) -> str:
    fields = [_text(source.get(k)) for k in ("authors", "journal", "year", "provider", "openalex_id", "work_type")]
    for key in ("doi", "pmid"):
        if value := _text(source.get(key)):
            fields.append(f"{key.upper()} {value}")
    return " · ".join(filter(None, fields))


def _scope(source: dict, english: bool) -> str:
    location = _text(source.get("location"))
    missing = "Unspecified" if english else "未标注"
    fields = [_text(source.get("kind")) or missing, _EN.get(location, missing) if english else location or missing]
    if locator := _text(source.get("locator")):
        fields.append(locator)
    return " · ".join(fields)


def _document_anchor(report: dict, source: dict) -> str:
    digest = _text(source.get("document_sha256"))
    if report.get("deep_review") and re.fullmatch(r"[0-9a-f]{64}", digest):
        for i, doc in enumerate(report.get("documents", []), 1):
            if digest == doc.get("sha256") and source.get("uid") == doc.get("uid"):
                return f"#doc-{i}"
    return ""


def _document_rows(report: dict, english: bool) -> Iterator[tuple[str, str, str]]:
    """Keep acquisition, text processed and actual citation location distinct."""
    labels = ({"read": "All extracted text reviewed", "partial": "Partial text reviewed",
               "failed": "Full-text review unavailable", "excluded": "Full text not used"} if english else
              {"read": "已处理全部提取文本", "partial": "仅处理部分文本",
               "failed": "正文研读未完成", "excluded": "未采用正文"})
    for doc in report.get("documents", []):
        title = _text(doc.get("title")) or ("Untitled" if english else "未提供题名")
        total = doc.get("characters") or 0
        reviewed = doc.get("reviewed_chars") or 0
        status = doc.get("status")
        if status == "read" and (not reviewed or reviewed != total):
            status = "partial" if reviewed else "failed"
        details = [labels.get(status, labels["failed"])]
        origin = ("Uploaded PDF" if english else "上传 PDF") if doc.get("kind") == "pdf" else _text(doc.get("via"))
        if origin:
            details.append(origin)
        if pmcid := _text(doc.get("pmcid")):
            details.append(pmcid)
        if pages := doc.get("page_count"):
            details.append(f"Pages {pages}" if english else f"{pages} 页")
        if total:
            details.append(f"Characters reviewed {reviewed}/{total}" if english else f"已处理 {reviewed}/{total} 字符")
        if reason := _text(doc.get("reason")):
            if english and reason in _EN:
                details.append(_EN[reason])
            elif not english or not re.search(r"[\u3400-\u9fff]", reason):
                details.append(reason)
            elif code := re.search(r"HTTP\s*[1-5][0-9]{2}\b", reason):
                details.append(code[0])
        sections = [_text(s) for s in doc.get("sections", []) if s]
        if english:
            sections = [s for s in sections if not re.search(r"[\u3400-\u9fff]", s)]
        notes = ", ".join(sections[:6]) + (" …" if len(sections) > 6 else "")
        digest = _text(doc.get("sha256"))
        if re.fullmatch(r"[0-9a-f]{64}", digest):
            notes = " · ".join(filter(None, [notes, f"SHA-256 {digest[:12]}…"]))
        yield title, " · ".join(details), notes


def _document_note(report: dict, english: bool) -> str:
    used = any(doc.get("reviewed_chars") and doc.get("status") in {"read", "partial"}
               for doc in report.get("documents", []))
    if english:
        return ("" if used else "No full text was reviewed. ") + (
            "Counts cover extracted text only. Figures, images and scanned tables were not interpreted. "
            "PDF page numbers count physical pages from the first page.")
    return ("" if used else "本次未采用全文。") + (
        "统计仅覆盖已提取的文字。图像、图表和扫描表格未作图像识别。PDF 页码从文件首页开始计数。")


def _stamp(report: dict, english: bool) -> str:
    if english:
        return (
            f"{_text(report['generated_at'])} · Searches {len(report['queries'])} · "
            f"Sources {len(report['sources'])} · Review time {_text(report['elapsed'])} s"
        )
    return (
        f"{_text(report['generated_at'])}　·　{len(report['queries'])} 次检索　·　"
        f"{len(report['sources'])} 篇来源　·　耗时 {_text(report['elapsed'])} 秒"
    )


def _english_report(report: dict) -> dict:
    """Combine the validated translation with the original run's screening ledger."""
    translation = report.get("english")
    required = {"title", "summary", "question", "sources", "sections"}
    if not isinstance(translation, dict) or not required.issubset(translation):
        raise ValueError("English review unavailable or incomplete")
    shared = ("generated_at", "elapsed", "queries", "library", "review_status", "deep_review", "documents")
    return {**translation, **{k: report[k] for k in shared if k in report}}


def english_markdown(report: dict) -> str:
    return _markdown(_english_report(report), english=True)


def markdown(report: dict) -> str:
    """Produce a portable UTF-8 Markdown document with explicit source anchors."""
    return _markdown(report, english=False)


def _markdown(report: dict, *, english: bool) -> str:
    tr = _EN.__getitem__ if english else str
    space = " " if english else "　"
    sources = _index(report)
    lines = [
        f"# {_md(report['title'])}", f"ResearchPilot · {_md(_stamp(report, english))}",
        *(f"**{label}**{space}{_md(value)}" for label, value in _context(report, english)),
        f"**{tr('研究问题')}**{space}{_md(report['question'])}", "## " + tr("摘要"), _md(report["summary"]),
    ]
    if scope := _coverage(report, english):
        lines.extend(["## " + tr("检索与筛选"), *map(_md, scope)])
    for section in report["sections"]:
        lines.append(f"## {_md(section['heading'])}")
        for point in section["points"]:
            refs = " ".join(f"[\\[{n}\\]](#ref-{n})" for n in point["refs"]) or tr("（待验证）")
            lines.append(f"- {_md(point['text'])} {refs}")
    if report.get("deep_review"):
        lines.extend(["## " + tr("全文阅读范围"), _document_note(report, english)])
        for i, (title, details, notes) in enumerate(_document_rows(report, english), 1):
            lines.extend([f'<a id="doc-{i}"></a>', f"### {i}. {_md(title)}", _md(details)])
            if notes:
                lines.append(_md(notes))
    lines.append("## " + tr("来源与证据"))
    if not sources:
        lines.append(tr("没有可供核对的来源。"))
    for n, source in sources.items():
        title = _md(source.get("title")) or tr("未提供题名")
        if url := _link(source):
            title = f"[{title}]({url})"
        lines.extend([
            f'<a id="ref-{n}"></a>', f"### {n}. {title}",
            f"**{_md(_scope(source, english))}**{space}{_md(_metadata(source))}",
        ])
        if anchor := _document_anchor(report, source):
            lines.append(f"[{tr('查看阅读范围')}]({anchor})")
        if quote := _md(source.get("quote")):
            lines.append(f"> {quote}")
        if comment := _md(source.get("comment")):
            lines.append(f"**{tr('解读')}**{space}{comment}")
    if "library" in report:
        lines.extend(["## " + tr("纳入文献"), tr(_LIBRARY_NOTE)])
        columns = (["Title", "Category and citation", "Metadata", "Evidence available"] if english
                   else ["题名", "分类与引用", "题录", "证据范围", "纳入理由"])
        table = ["| " + " | ".join(columns) + " |", "|---" * len(columns) + "|"]
        included = list(_included(report))
        for row in included:
            title = _md(row["title"])
            if url := _record(row)[2]:
                title = f"[{title}]({url})"
            table.append("| " + " | ".join([title, *map(_md, _library_row(row, sources, english))]) + " |")
        lines.append("\n".join(table) if included else tr("本次未纳入文献。"))
    lines.append("## " + tr("检索附录"))
    for i, search in enumerate(report["queries"], 1):
        stats = _md(_search_stats(search, english))
        details = f"({stats})" if english else f"（{stats}）"
        lines.append(f"{i}. {_md(search['query'])}{space}{details}")
    lines += ["## " + tr("解读边界"), tr(_LIMIT)]
    return "\n\n".join(lines) + "\n"


_STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#f1f4f7;color:#192d3b;font:16px/1.85 system-ui,"Microsoft YaHei",sans-serif}
main{max-width:930px;margin:28px auto;padding:clamp(20px,6vw,72px);background:white;overflow-wrap:anywhere}
header{border-top:4px solid #15545b;padding-top:14px}
header b{font-size:17px;letter-spacing:.04em;color:#126061}
small,.meta,footer{font-size:13px;color:#536775;line-height:1.7}
small{display:block;font-variant-numeric:tabular-nums}
h1,h2,h3{line-height:1.45;margin:0 0 12px;break-after:avoid}
h1{font:700 clamp(24px,4vw,36px)/1.4 Georgia,"Songti SC",SimSun,serif;margin-top:26px}
h2{font-size:21px;border-bottom:1px solid #cbd9df;padding-bottom:8px;margin-top:35px}
h3{font-size:17px;margin:6px 0}
p{margin:8px 0;orphans:2;widows:2}
header p{font-size:15px;color:#415664}
aside{padding:18px 22px;margin-top:25px;background:#eef6f4;border-left:3px solid #258077}
aside b,.scope{color:#116561;font-size:14px;font-weight:650}
ul,ol{padding-left:1.4em;margin:12px 0}
li{margin:10px 0}li::marker{color:#216e6b}
a{color:#155e76;text-underline-offset:3px}
sup a{display:inline-block;padding:0 3px;font-weight:650;text-decoration:none}
a:hover,a:focus{text-decoration:underline}
article{border-bottom:1px solid #dce5e9;padding:14px 0 18px;scroll-margin-top:10px}
article:target{background:#f2f9f8}article p{font-size:15px}
blockquote{margin:14px 0 10px;padding-left:16px;border-left:2px solid #94b3bf;
font:17px/1.55 Georgia,"Songti SC",serif;color:#294956}
ol{font-size:14px}ol span{color:#526874}
.library{width:100%;border-collapse:collapse;table-layout:fixed;font-size:14px;line-height:1.65}
.library th,.library td{text-align:left;vertical-align:top;padding:10px;border-bottom:1px solid #dce5e9}
.library th{background:#eef6f4;color:#116561;font-weight:650}
.library th:nth-child(2){width:21%}.library small{margin-top:6px}
@media screen and (max-width:580px){.library thead{display:none}.library tr,.library td{display:block}
.library td{border:0;padding:4px 0}.library tr{padding:10px 0;border-top:1px solid #dce5e9}}
footer{margin-top:26px;border-top:1px solid #cbd9df;padding-top:14px}
@page{size:A4;margin:17mm 18mm}
@media print{body,main{margin:0;padding:0;background:white;font-size:10.5pt;line-height:1.65}
h1{font-size:21pt}h2{font-size:15pt;margin-top:20px}h3{font-size:12pt}
article p,blockquote,ol{font-size:10pt}small,.meta,.scope,footer{font-size:9pt}
article,li,aside,tr{break-inside:avoid}a{color:inherit;text-decoration:none}}
"""


def english_html(report: dict) -> str:
    return _html(_english_report(report), english=True)


def html(report: dict) -> str:
    """Render the same source ledger as a standalone, printable HTML document."""
    return _html(report, english=False)


def _html(report: dict, *, english: bool) -> str:
    tr = _EN.__getitem__ if english else str
    space = " " if english else "　"
    language = "en" if english else "zh-CN"
    sources = _index(report)
    title = _h(report["title"])
    label = tr("文献综述" if "library" in report else "文献研究报告")
    parts = [
        f'<!doctype html><html lang="{language}"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta name="referrer" content="no-referrer">',
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">""",
        f"<title>{title} · ResearchPilot</title><style>{_STYLE}</style></head>",
        f"<body><main><header><b>ResearchPilot{space}/{space}{label}</b>",
        f"<small>{_h(_stamp(report, english))}</small><h1>{title}</h1>",
        *(f"<p><strong>{label}</strong>{space}{_h(value)}</p>" for label, value in _context(report, english)),
        f"<p><strong>{tr('研究问题')}</strong>{space}{_h(report['question'])}</p></header>",
        f"<aside><b>{tr('摘要')}</b><p>{_h(report['summary'])}</p></aside>",
    ]
    if scope := _coverage(report, english):
        parts.append(f"<h2>{tr('检索与筛选')}</h2>")
        parts.extend(f"<p>{_h(line)}</p>" for line in scope)
    for section in report["sections"]:
        parts.append(f"<h2>{_h(section['heading'])}</h2><ul>")
        for point in section["points"]:
            refs = "".join(f'<a href="#ref-{n}">[{n}]</a>' for n in point["refs"])
            label = f"<sup>{refs}</sup>" if refs else f'<span class="meta">{tr("（待验证）")}</span>'
            parts.append(f"<li>{_h(point['text'])} {label}</li>")
        parts.append("</ul>")
    if report.get("deep_review"):
        parts.extend([f"<h2>{tr('全文阅读范围')}</h2>", f'<p class="meta">{_document_note(report, english)}</p>'])
        for i, (title, details, notes) in enumerate(_document_rows(report, english), 1):
            parts.append(f'<article id="doc-{i}"><h3>{i}. {_h(title)}</h3>'
                         f'<p>{_h(details)}</p><small>{_h(notes)}</small></article>')
    parts.append(f"<h2>{tr('来源与证据')}</h2>")
    if not sources:
        parts.append(f"<p>{tr('没有可供核对的来源。')}</p>")
    for n, source in sources.items():
        title = _h(source.get("title")) or tr("未提供题名")
        if url := _link(source):
            title = f'<a href="{url}" target="_blank" rel="noopener noreferrer">{title}</a>'
        parts.extend([
            f'<article id="ref-{n}"><div class="scope">[{n}]{space}{_h(_scope(source, english))}</div>',
            f'<h3>{title}</h3><div class="meta">{_h(_metadata(source))}</div>',
        ])
        if anchor := _document_anchor(report, source):
            parts.append(f'<small><a href="{anchor}">{tr("查看阅读范围")}</a></small>')
        if quote := _h(source.get("quote")):
            parts.append(f"<blockquote>{quote}</blockquote>")
        if comment := _h(source.get("comment")):
            parts.append(f"<p><strong>{tr('解读')}</strong>{space}{comment}</p>")
        parts.append("</article>")
    if "library" in report:
        parts.extend([f"<h2>{tr('纳入文献')}</h2>", f'<p class="meta">{tr(_LIBRARY_NOTE)}</p>'])
        columns = (["Title and metadata", "Category and citation", "Evidence available"] if english
                   else ["题名与题录", "分类与引用", "纳入理由"])
        headings = "".join(f"<th>{name}</th>" for name in columns)
        parts.append(f'<table class="library"><thead><tr>{headings}</tr></thead><tbody>')
        included = list(_included(report))
        for row in included:
            title = _h(row["title"])
            if url := _record(row)[2]:
                title = f'<a href="{url}" target="_blank" rel="noopener noreferrer">{title}</a>'
            label, details, access, *reason = map(_h, _library_row(row, sources, english))
            if reason:
                label += f"<small>{access}</small>"
            parts.append(f"<tr><td>{title}<small>{details}</small></td><td>{label}</td>"
                         f"<td>{reason[0] if reason else access}</td></tr>")
        if not included:
            parts.append(f'<tr><td colspan="3">{tr("本次未纳入文献。")}</td></tr>')
        parts.append("</tbody></table>")
    parts.append(f"<h2>{tr('检索附录')}</h2><ol>")
    for search in report["queries"]:
        parts.append(f"<li>{_h(search['query'])}{space}<span>{_h(_search_stats(search, english))}</span></li>")
    parts.append(f"</ol><footer><strong>{tr('解读边界')}</strong><p>{tr(_LIMIT)}</p></footer></main></body></html>")
    return "\n".join(parts) + "\n"
