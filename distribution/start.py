"""Desktop entry point. No browser-supplied commands, credentials or file paths."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WIN = sys.platform == "win32"
CLI = ROOT / "bin" / ("codex.exe" if WIN else "codex")
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
sys.path[:0] = [str(ROOT), str(ROOT / "packages")]

from live_review import engine, server  # noqa: E402


def clean_environment():
    for key in list(os.environ):
        if key.upper().startswith(("OPENAI_", "CODEX_")) and key.upper() != "CODEX_HOME":
            del os.environ[key]
    for key in ("RESEARCHPILOT_CODEX", "BROWSER", "RUST_LOG", "RUST_BACKTRACE"):
        os.environ.pop(key, None)
    engine.DESKTOP_CLI = str(CLI)


def invoke(*args, seconds=12):
    with tempfile.TemporaryDirectory(prefix="rp-account-") as cwd:
        return subprocess.run(
            [str(CLI), *args], stdin=subprocess.DEVNULL, capture_output=True,
            creationflags=HIDDEN, timeout=seconds, cwd=cwd,
        )


def has_chatgpt():
    try:
        status = invoke("login", "status")
        return status.returncode == 0 and b"logged in using chatgpt" in (
            status.stdout + status.stderr).lower()
    except (OSError, subprocess.SubprocessError):
        return False


def profile_dir():
    if WIN:
        return Path(os.environ["LOCALAPPDATA"]) / "ResearchPilot" / "Profile"
    return Path.home() / "Library" / "Application Support" / "ResearchPilot" / "Profile"


def choose_profile(separate):
    # The CLI owns credential storage. Never import, print, or copy an auth file.
    if not separate and has_chatgpt():
        return False
    home = profile_dir()
    home.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.environ["CODEX_HOME"] = str(home)
    return True


def open_url(url):
    if WIN:
        os.startfile(url)
    else:
        if subprocess.run(["/usr/bin/open", url], timeout=15).returncode:
            webbrowser.open(url)


def present_error():
    message = "ResearchPilot 启动失败。请检查文件是否完整，并确认安装包与电脑架构匹配。"
    if WIN:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "ResearchPilot", 16)
    elif sys.platform == "darwin":
        subprocess.run(["/usr/bin/osascript", "-e", f'display alert "ResearchPilot" message "{message}"'])


def desktop_html(page):
    button = '<button class="action" id="quit-rp" style="margin-left:10px">退出程序</button>'
    return page.replace('id="new" hidden>新问题</button>', 'id="new" hidden>新问题</button>'+button).replace(
        "</body>", "<script>"+EXIT_JS+"</script></body>")


EXIT_JS = """
document.getElementById('quit-rp').onclick=async()=>{
  if(!confirm('退出后本次未下载的结果会丢失。已下载的文件仍保留。确认退出？'))return;
  try{
    const res=await fetch('/desktop/exit',{method:'POST',
      headers:{'X-Research-Token':document.querySelector('meta[name=rp-token]').content}});
    if(res.ok){document.body.textContent='ResearchPilot 已退出，可以关闭此页。';}
    else{alert('任务仍在运行，请在完成后退出。');}
  }catch{alert('本地程序已关闭。');}
};
"""


class App(server.Workbench):
    def __init__(self, separate):
        self.isolated = choose_profile(separate)
        self.signed_in = has_chatgpt()
        self.state = "ready" if self.signed_in else "waiting"
        super().__init__(0)
        self.RequestHandlerClass = DesktopHandler
        self.page = desktop_html(self.page)
        self.welcome = (ROOT / "welcome.html").read_text(encoding="utf-8").replace("__TOKEN__", self.token)
        self.last_seen = time.monotonic()

    def login(self):
        # Only the dedicated local profile can be modified by a new sign-in.
        try:
            if self.isolated:
                result = invoke("-c", 'forced_login_method="chatgpt"', "login", seconds=300)
                if result.returncode == 0 and has_chatgpt():
                    with self.guard:
                        self.signed_in, self.state = True, "ready"
                    return
        except (OSError, subprocess.SubprocessError):
            pass
        with self.guard:
            self.state = "failed"

    def active(self):
        return self.state == "signing" or self._busy()

    def service_actions(self):
        # Expire orphaned processes without stopping an ongoing review or sign-in.
        with self.guard:
            if self.active():
                self.last_seen = time.monotonic()
            expired = time.monotonic() - self.last_seen > 3600
        if expired:
            threading.Thread(target=self.shutdown, daemon=True).start()


class DesktopHandler(server.Handler):
    def do_GET(self):
        app = self.server
        path = self.path.partition("?")[0]
        if path == "/desktop/status":
            if not self._allowed():
                return self._error(403, "请求已过期。")
            return self._send(200, json.dumps({"state": app.state}))
        if path == "/" and not app.signed_in:
            if not self._allowed(token=False):
                return self._error(403, "请求来源无效。")
            return self._send(200, app.welcome, "html")
        if path == "/" or path.startswith("/api/"):
            app.last_seen = time.monotonic()
        return super().do_GET()

    def do_POST(self):
        if not self._allowed():
            return self._error(403, "请在本机已打开的页面操作。")
        app = self.server
        app.last_seen = time.monotonic()
        if self.path == "/desktop/exit":
            with app.guard:
                if app.active():
                    return self._error(409, "有未完成任务。")
            self._send(200, "{}")
            app.shutdown()
            return
        if self.path == "/desktop/login":
            with app.guard:
                if not app.isolated or app.state not in ("waiting", "failed"):
                    return self._error(409, "请核实当前登录进度。")
                app.state = "signing"
                threading.Thread(target=app.login, daemon=True).start()
            return self._send(202, "{}")
        if not app.signed_in or not has_chatgpt():
            return self._error(401, "请退出并重新启动 ResearchPilot，使用自己的 ChatGPT 账号登录。")
        return super().do_POST()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--private-profile", action="store_true")
    args = parser.parse_args()
    clean_environment()
    if not CLI.is_file() or invoke("--version").returncode:
        raise OSError("Missing CLI")
    with App(args.private_profile) as app:
        if args.no_open:
            print(app.origin, app.state, flush=True)
        else:
            open_url(app.origin + "/")
        app.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception:
        if "--no-open" in sys.argv:
            raise
        present_error()
