"""Licensed full-text retrieval from the two fixed PMC services."""
from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Callable, Iterator

import httpx

from .literature import BASE, BIOC, LICENSES, Record

_PMC = re.compile(r"PMC[1-9][0-9]{0,9}")
_DOI = re.compile(r"10\.[0-9]{4,9}/[a-z0-9._;()/+-]{1,160}")
_SKIP = {"abstract", "trans-abstract", "ref-list", "ref", "ack", "fn-group", "article-meta",
         "article-title", "author-notes", "sub-article", "permissions", "supplementary-material"}
_LIMIT = 8_000_000
Log = Callable[[str], None]


class _Problem(ValueError):
    """Locally constructed reason safe to show in a report."""


def _get(client: httpx.Client, url: str, deadline: float, log: Log, params=None) -> bytes:
    """Never follow data-supplied links. Respect rate limits and one short retry."""
    delay = 0.45
    for attempt in range(2):
        if time.monotonic() + delay >= deadline:
            raise _Problem("全文获取已超时")
        time.sleep(delay)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _Problem("全文获取已超时")
        try:
            with client.stream("GET", url, params=params, headers={"Accept-Encoding": "identity"},
                               timeout=min(14, remaining), follow_redirects=False) as reply:
                status = reply.status_code
                if status != 200:
                    wait = reply.headers.get("Retry-After", "2")
                    if (not attempt and status in {408, 429, 500, 502, 503, 504}
                            and re.fullmatch(r"[0-9]{1,2}", wait) and int(wait) <= 10
                            and time.monotonic() + max(1, int(wait)) < deadline):
                        delay = max(1, int(wait))
                        log(f"全文接口暂不可用（HTTP {status}），等待后重试一次")
                        continue
                    raise _Problem(f"HTTP {status}")
                if reply.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise _Problem("不支持该正文传输编码")
                data = bytearray()
                for chunk in reply.iter_bytes(65536):
                    if time.monotonic() >= deadline:
                        raise _Problem("全文获取已超时")
                    if len(data) + len(chunk) > _LIMIT:
                        raise _Problem("正文超过读取上限")
                    data.extend(chunk)
                return bytes(data)
        except httpx.HTTPError:
            if attempt:
                raise _Problem("全文接口连接失败") from None
            delay = 1
            log("全文接口连接失败，等待后重试一次")
    raise _Problem("全文获取失败")


def resolve_oa(client: httpx.Client, papers: list[Record], deadline: float, log: Log) -> None:
    """Enrich by verified exact DOI only. No titles, local files or other user metadata leave the host."""
    wanted = defaultdict(list)
    for p in papers[:24]:
        doi = p.doi.strip().lower()
        if p.provider in {"Crossref", "OpenAlex"} and not p.pmcid and _DOI.fullmatch(doi):
            wanted[doi].append(p)
    keys = list(wanted)
    for start in range(0, len(keys), 6):
        batch = keys[start:start+6]
        query = " OR ".join(f'DOI:"{key}"' for key in batch)
        params = {"query": f"({query}) AND SRC:MED", "resultType": "core", "format": "json", "pageSize": 30}
        matches = defaultdict(set)
        try:
            raw = _get(client, BASE + "search", deadline, log, params)
            rows = json.loads(raw)["resultList"]["result"]
            if not isinstance(rows, list):
                raise ValueError
            for row in rows[:30]:
                if not isinstance(row, dict) or row.get("source") != "MED":
                    continue
                doi = str(row.get("doi")).strip().lower()
                pmc = str(row.get("pmcid"))
                license_id = str(row.get("license")).strip().lower()
                if doi not in batch or not _PMC.fullmatch(pmc):
                    continue
                if (str(row.get("isRetracted")).lower() in {"true", "1", "y", "yes"}
                        or "retract" in str(row.get("pubTypeList")).lower()
                        or re.match(r"^\[?retract(?:ed|ion)\b", str(row.get("title")), re.I)):
                    license_id = ""
                matches[doi].add((pmc, license_id))
        except (ValueError, TypeError, KeyError, RecursionError):
            log("部分 DOI 未能在 Europe PMC 核实开放全文许可")
            if time.monotonic() >= deadline:
                break
            continue
        for doi, hits in matches.items():
            if len(hits) == 1:
                pmc, license_id = next(iter(hits))
                if license_id in LICENSES:
                    for p in wanted[doi]:
                        p.pmcid, p.license = pmc, license_id


def _normalized(value: str) -> str:
    return " ".join(value.split())


def _parse_xml(data: bytes) -> ET.Element:
    # JATS can include an external DOCTYPE. Never load an external DTD, internal
    # entities or XInclude. Require UTF-8 and cap both tag count and nesting.
    xml = data.decode("utf-8-sig")
    if "\0" in xml or "<!ENTITY" in xml or re.search(r"<!DOCTYPE[^>]*\[", xml):
        raise _Problem("不支持该 XML 声明")
    parser = ET.XMLPullParser(events=("start", "end"))
    root = None
    count = depth = 0
    for i in range(0, len(xml), 65536):
        parser.feed(xml[i:i+65536])
        for event, element in parser.read_events():
            if event == "start":
                count += 1
                depth += 1
                if count > 100_000 or depth > 80:
                    raise _Problem("正文结构超过上限")
                if root is None:
                    root = element
                element.tag = element.tag.rsplit("}", 1)[-1]
            else:
                depth -= 1
    parser.close()
    if root is None or root.tag != "article":
        raise _Problem("未返回论文")
    return root


def _inline(node: ET.Element) -> str:
    text = [node.text or ""]
    for child in node:
        if child.tag not in _SKIP | {"fig", "table-wrap", "table"}:
            text.append(_inline(child))
        text.append(child.tail or "")
    return "".join(text)


def _child(node: ET.Element, name: str) -> str:
    found = node.find(name)
    return _normalized(_inline(found)) if found is not None else ""


def _walk(node: ET.Element, section: str) -> Iterator[tuple[str, str]]:
    tag = node.tag
    if tag in _SKIP:
        return
    if tag == "sec":
        title = _child(node, "title") or node.get("sec-type") or ""
        if title:
            section = (section + " / " + title if section else title)[-180:]
    if tag in {"table-wrap", "fig"}:
        marker = _child(node, "label") or node.get("id") or ("Table" if tag == "table-wrap" else "Figure")
        section = marker[:100] + (" · " + section[:75] if section else "")
    if tag == "tr":
        cells = [_normalized(_inline(c)) for c in node if c.tag in {"td", "th"}]
        if any(cells):
            yield section or "Table", " | ".join(cells)
        return
    if tag == "caption":
        if title := _child(node, "title"):
            yield section, title
        if not len(node) and node.text:
            yield section, node.text
    if tag == "p":
        yield section or "Body", _inline(node)
        # JATS permits a table or figure inside a narrative paragraph.
        for child in node:
            if child.tag in {"table-wrap", "fig", "table"}:
                yield from _walk(child, section)
        return
    for child in node:
        yield from _walk(child, section)


def _xml(data: bytes, paper: Record) -> Iterator[tuple[str, str]]:
    root = _parse_xml(data)
    found = False
    for node in root.findall("./front/article-meta/article-id"):
        key = node.get("pub-id-type")
        value = (node.text or "").strip()
        if key in {"pmc", "pmcid", "pmcaid"}:
            if "PMC" + value.removeprefix("PMC") != paper.pmcid:
                raise _Problem("全文编号不一致")
            found = True
        if key == "doi" and paper.doi and value.lower() != paper.doi.lower():
            raise _Problem("DOI 不一致")
        if key == "pmid" and paper.pmid and value != paper.pmid:
            raise _Problem("PMID 不一致")
    if not found or "retract" in root.get("article-type", "").lower():
        raise _Problem("无法核实论文编号或状态")
    for body in root.findall("./body"):
        yield from _walk(body, "")
    for floats in root.findall("./floats-group"):
        yield from _walk(floats, "")


def _bioc(data: bytes, paper: Record) -> Iterator[tuple[str, str]]:
    collections = json.loads(data)
    docs = [doc for entry in collections for doc in entry["documents"]]
    if len(docs) != 1 or docs[0]["id"] != paper.pmcid:
        raise _Problem("全文编号不一致")
    labels = {}
    for part in docs[0]["passages"]:
        info = part["infons"]
        group = str(info.get("section_type") or "BODY").upper()
        kind = str(info.get("type") or "").lower()
        if (info.get("article-id_doi") and paper.doi
                and str(info["article-id_doi"]).lower() != paper.doi.lower()):
            raise _Problem("DOI 不一致")
        if info.get("article-id_pmid") and paper.pmid and str(info["article-id_pmid"]) != paper.pmid:
            raise _Problem("PMID 不一致")
        if (group in {"REF", "REFERENCES", "ABSTRACT", "TITLE", "ACK_FUND", "AUTH_CONT", "SUPPL"}
                or kind in {"front", "abstract", "ref", "reference", "title"}):
            continue
        text = part.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        if kind.startswith("title_"):
            labels[group] = _normalized(text)[:180]
        elif group in {"TABLE", "FIG", "FIGURE"} or kind.startswith(("table", "fig")):
            label = "Table" if kind.startswith("table") or group == "TABLE" else "Figure"
            marker = f"{label} {info.get('id', '')}".strip()[:160]
            for row in text.splitlines():
                yield marker, row.replace("\t", " | ")
        else:
            yield labels.get(group, group.title()), text


def fetch_full(client: httpx.Client, paper: Record, deadline: float, log: Log, *, preferred_via: str = "") -> dict:
    """Return section-labelled body text only. Failure never upgrades abstract provenance."""
    if paper.provider not in {"Europe PMC", "Crossref", "OpenAlex"} or not _PMC.fullmatch(paper.pmcid or ""):
        raise ValueError("没有可核实的 PMC 编号")
    if paper.license not in LICENSES:
        raise ValueError("缺少允许读取的开放许可")
    errors = []
    options = (
        ("Europe PMC XML", BASE + paper.pmcid + "/fullTextXML", _xml),
        ("NCBI BioC", BIOC + paper.pmcid + "/unicode", _bioc),
    )
    if preferred_via == "NCBI BioC":
        options = options[::-1]
    for via, url, parser in options:
        try:
            data = _get(client, url, deadline, log)
            parts = []
            length = 0
            for section, raw in parser(data, paper):
                text = _normalized(raw)
                if not text:
                    continue
                length += len(text) + len(section)
                if length > 1_000_000 or len(parts) >= 20_000 or time.monotonic() >= deadline:
                    raise _Problem("全文处理超过上限")
                parts.append((section[:180] or "Body", text))
            if not parts:
                raise _Problem("未取得正文")
            return dict(pmcid=paper.pmcid, license=paper.license, via=via, parts=parts)
        except (ValueError, TypeError, KeyError, ET.ParseError, RecursionError, AttributeError) as exc:
            reason = str(exc) if isinstance(exc, _Problem) else "正文格式不正确"
            errors.append(f"{via} {reason}")
            if time.monotonic() >= deadline:
                break
    raise ValueError("，".join(errors))
