"""Loopback-only, single-user workbench for live public-literature questions."""

import argparse
import json
import re
import secrets
import threading
import time
import webbrowser
from copy import deepcopy
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .deep import uploads
from .disciplines import DISCIPLINES, validate_settings
from .engine import investigate
from .exports import html, library_csv, markdown, ris

_PAGE = Path(__file__).with_name("workbench.html")
_RUN = re.compile(r"/api/run/([A-Za-z0-9_-]{32})")
_ENGLISH = re.compile(r"/api/run/([A-Za-z0-9_-]{32})/english")
_DOWNLOAD = re.compile(r"/download/([A-Za-z0-9_-]{32})/report\.(html|json|md|csv|ris)")
_DOWNLOAD_EN = re.compile(r"/download/([A-Za-z0-9_-]{32})/report-en\.(html|md)")
_TYPES = {"html": "text/html", "json": "application/json", "md": "text/markdown",
          "csv": "text/csv", "ris": "application/x-research-info-systems"}
_EXPORTERS = {"html": html, "md": markdown, "csv": library_csv, "ris": ris}
_NO_SOURCES = "本次研究没有可引用的文献，无法生成英文综述。"


def _event(item: dict, message: str) -> None:
    item["events"].append({"at": time.strftime("%H:%M:%S"), "message": message})


class Workbench(ThreadingHTTPServer):
    def __init__(self, port: int):
        self.token = secrets.token_urlsafe(32)
        config = json.dumps(DISCIPLINES, ensure_ascii=False).replace("<", "\\u003c")
        self.page = (_PAGE.read_text(encoding="utf-8").replace("__TOKEN__", self.token)
                     .replace("__DISCIPLINES__", config))
        self.guard = threading.Lock()
        self.runs: dict[str, dict] = {}
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host

    def _busy(self) -> bool:
        return any(item["status"] == "running" or item.get("english_status") == "running"
                   for item in self.runs.values())

    def submit(self, question: str, discipline: str = "auto", focus: str = "",
               english: bool = False, *, deep=False, pdfs=()) -> str | None:
        discipline, focus = validate_settings(discipline, focus)
        with self.guard:
            if self._busy():
                return None
            job_id = secrets.token_urlsafe(24)
            item = dict(id=job_id, question=question, discipline=discipline, focus=focus,
                        status="running", events=[], error="", report=None,
                        english_status="idle", english_error="")
            self.runs[job_id] = item
            try:
                threading.Thread(target=self._execute, args=(item, english, deep, pdfs), daemon=True).start()
            except RuntimeError:
                del self.runs[job_id]
                return None
            if len(self.runs) > 8:
                del self.runs[next(iter(self.runs))]
            return job_id

    def _log(self, item: dict, message: str) -> None:
        with self.guard:
            _event(item, message)

    def _execute(self, item: dict, english: bool = False, deep=False, pdfs=()) -> None:
        try:
            report = investigate(item["question"], partial(self._log, item),
                                 discipline=item["discipline"], focus=item["focus"], deep=deep, pdfs=pdfs)
            if not isinstance(report, dict):
                raise TypeError
        except RuntimeError as exc:
            error = str(exc)[:500] or "本次研究未完成。"
        except Exception as exc:
            error = f"本次研究未完成（{type(exc).__name__}）。"
        else:
            # Publish Chinese and reserve the worker together so polling never sees a gap.
            with self.guard:
                item.update(status="done", report=report)
                if not english:
                    return
                if not report.get("sources"):
                    item.update(english_status="error", english_error=_NO_SOURCES)
                    _event(item, _NO_SOURCES)
                    return
                item["english_status"] = "running"
            self._translate(item)
            return
        with self.guard:
            item.update(status="error", error=error)

    def start_english(self, job_id: str) -> tuple[int, str]:
        with self.guard:
            item = self.runs.get(job_id)
            if item is None:
                return 404, "研究记录已失效。"
            if self._busy():
                return 409, "服务正忙，请等待当前任务结束。"
            if item["status"] != "done" or not item["report"].get("sources"):
                return 409, _NO_SOURCES
            if "english" in item["report"]:
                return 409, "英文综述已生成。"
            item.update(english_status="running", english_error="")
            try:
                threading.Thread(target=self._translate, args=(item,), daemon=True).start()
            except RuntimeError:
                error = "英文综述任务未启动，请稍后重试。"
                item.update(english_status="error", english_error=error)
                _event(item, error)
                return 503, error
            return 202, ""

    def _translate(self, item: dict) -> None:
        report = item["report"]
        try:
            from .english import translate

            self._log(item, "正在根据中文报告生成英文综述。")
            projection = translate(deepcopy(report), partial(self._log, item))
            if not isinstance(projection, dict) or not projection:
                raise ValueError
        except Exception as exc:
            error = f"英文综述未生成（{type(exc).__name__}）。中文报告仍可用，请稍后重试。"
            with self.guard:
                item.update(english_status="error", english_error=error)
                _event(item, error)
            return
        with self.guard:
            item.update(english_status="done", report={**report, "english": projection})
            _event(item, "英文综述已生成，可下载 HTML 或 Markdown。")

    def snapshot(self, job_id: str) -> dict | None:
        with self.guard:
            item = self.runs.get(job_id)
            if item is not None:
                return {**item, "events": list(item["events"])}
        return None

    def handle_error(self, request, client_address):
        # Do not emit request contents or exception details to a shared console.
        pass


class Handler(BaseHTTPRequestHandler):
    server: Workbench
    timeout = 12

    def log_message(self, *args):
        # URLs can include a download capability.
        pass

    def _send(self, status: int, text: str, kind: str = "json", download: bool = False):
        data = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", _TYPES[kind] + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                         "script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; "
                         "form-action 'none'; frame-ancestors 'none'")
        if download:
            name = "report-en" if _DOWNLOAD_EN.fullmatch(self.path.partition("?")[0]) else "report"
            self.send_header("Content-Disposition", f'attachment; filename="ResearchPilot-{name}.{kind}"')
        self.end_headers()
        self.wfile.write(data)

    def _error(self, status: int, message: str):
        self._send(status, json.dumps({"error": message}, ensure_ascii=False))

    def _allowed(self, *, token: bool = True) -> bool:
        origins = self.headers.get_all("Origin", [])
        if (self.headers.get_all("Host") != [self.server.host]
                or ((self.command == "POST" or origins) and origins != [self.server.origin])
                or self.headers.get("Sec-Fetch-Site") == "cross-site" and self.path.startswith(("/api/", "/download/"))):
            return False
        if not token:
            return True
        values = self.headers.get_all("X-Research-Token", [])
        return (len(values) == 1 and values[0].isascii()
                and secrets.compare_digest(values[0], self.server.token))

    def do_POST(self):
        if not self._allowed():
            return self._error(403, "请求来自其他页面或已过期，请刷新后重试。")
        match = _ENGLISH.fullmatch(self.path)
        if self.path != "/api/run" and not match:
            return self._error(404, "路径不存在。")
        max_json = 16384 if match else 28*1024*1024
        sizes = self.headers.get_all("Content-Length", [])
        if (self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers
                or len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,8}", sizes[0]) or int(sizes[0]) > max_json):
            return self._error(400, "请使用大小合适的 JSON 请求。")
        try:
            body = json.loads(self.rfile.read(int(sizes[0])).decode("utf-8"))
        except (ValueError, RecursionError):
            return self._error(400, "请发送有效的 JSON。")
        if match:
            if body != {}:
                return self._error(400, "生成英文综述时请发送空 JSON 对象。")
            status, message = self.server.start_english(match[1])
            if status != 202:
                return self._error(status, message)
            return self._send(202, json.dumps({"id": match[1]}))
        if not isinstance(body, dict) or not isinstance(body.get("english", False), bool):
            return self._error(400, "请使用 JSON 对象，英文综述选项只接受布尔值。")
        try:
            question = body.get("question")
            if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000:
                raise ValueError
            question = question.strip()
            question.encode("utf-8")
            if any(ord(char) < 32 and char not in "\r\n\t" for char in question):
                raise ValueError
        except (ValueError, RecursionError):
            return self._error(400, "请提供 1 至 1000 个字符的公开研究问题。")
        try:
            discipline, focus = validate_settings(body.get("discipline", "auto"), body.get("focus", ""))
        except ValueError:
            return self._error(400, "请选择有效的研究方向，细分方向不超过 80 字。")
        try:
            pdfs = uploads(body)
        except ValueError as exc:
            return self._error(400, str(exc))
        job_id = self.server.submit(question, discipline, focus, english=body.get("english", False),
                                    deep=body.get("deep", False), pdfs=pdfs)
        if job_id is None:
            return self._error(409, "服务正忙，请等待当前任务结束。")
        self._send(202, json.dumps({"id": job_id}))

    def do_GET(self):
        path = self.path.partition("?")[0]
        if not self._allowed(token=path.startswith("/api/")):
            return self._error(403, "请求来源或访问凭证无效，请刷新。")
        if path == "/":
            return self._send(200, self.server.page, "html")
        if path == "/favicon.ico":
            return self._send(204, "")
        match = _RUN.fullmatch(path) or _DOWNLOAD.fullmatch(path) or _DOWNLOAD_EN.fullmatch(path)
        if not match:
            return self._error(404, "路径不存在。")
        item = self.server.snapshot(match[1])
        if item is None:
            return self._error(404, "记录不可用。服务重启或超过保留数量后，历史记录会失效。")
        if match.re is _RUN:
            return self._send(200, json.dumps(item, ensure_ascii=False))
        if item["status"] != "done":
            return self._error(409, "本次研究尚未生成可下载的报告。")
        report = item["report"]
        kind = match[2]
        try:
            if match.re is _DOWNLOAD_EN:
                if not report.get("english"):
                    return self._error(409, "英文综述尚未生成。")
                from .exports import english_html, english_markdown

                content = (english_html if kind == "html" else english_markdown)(report)
            elif kind == "json":
                content = json.dumps({**report, "events": item["events"]}, ensure_ascii=False, indent=2)
            else:
                content = _EXPORTERS[kind](report)
        except Exception as exc:
            return self._error(500, f"报告导出失败（{type(exc).__name__}）。")
        self._send(200, content, kind, download=True)


def make_server(port: int = 8765) -> Workbench:
    return Workbench(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()
    with make_server(args.port) as server:
        print(f"ResearchPilot  {server.origin}/", flush=True)
        if not args.no_open:
            webbrowser.open(server.origin + "/")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
