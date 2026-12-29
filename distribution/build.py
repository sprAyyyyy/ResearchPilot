"""Build per-architecture payloads from verified runtimes and locked dependencies."""
from __future__ import annotations

import base64
import hashlib
import importlib.metadata
import plistlib
import sys
import tarfile
import zipfile
from pathlib import Path

from branding import icons

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
BASE = PROJECT.parent
CACHE = BASE / ".tools" / "rp-payload"
OUT = BASE / "ResearchPilot-Windows-v0.5"
RUNTIMES = BASE / ".tools" / "bundle-runtimes"
VERSION = "0.5.0"
PY = "3.12.16"
INTEGRITY = {
    "win32-x64": "d2lvL89PG2IqUOoF66EeGOUP9swhXcXDrjcEUqf0oEwa6jUWbGGpi6pnZWugr4UsqsHNcPgMlA5JnHINRH6g0Q==",
    "darwin-arm64": "19IG8fNGmwNPqdkP9EusfDJKCP1iexr+WqpgUMSBD5fSstK25p4G+g4w43G1Mlu286PI+nFEDWyA1bjVSTxAJA==",
    "darwin-x64": "ActayWiZ1sOVQCZkZEMFzRB5eEYi8Baiesav+QLZSkwjH8ZTPMRVVM/9mRkHRXv0LYdsjYrEr8okKSPNiqmHCA==",
}
LAYOUT = {
    "win32-x64": ("windows-x86_64", "x86_64-pc-windows-msvc", "payload.zip"),
    "darwin-arm64": ("macos-aarch64", "aarch64-apple-darwin", "ResearchPilot-Mac-AppleSilicon.zip"),
    "darwin-x64": ("macos-x86_64", "x86_64-apple-darwin", "ResearchPilot-Mac-Intel.zip"),
}
MODULES = ("__init__.py", "broad.py", "disciplines.py", "catalog.py", "engine.py", "english.py", "exports.py", "literature.py", "deep.py", "pdf_extract.py", "open_text.py", "server.py", "workbench.html")
DEPS = ("httpx", "anyio", "typing_extensions", "httpcore", "certifi", "h11", "idna", "pypdf")
MAC = b"""#!/bin/sh
set -eu
cd -P "$(dirname "$0")/../Resources"
exec ./runtime/bin/python3.12 -I -B ./start.py
"""


def module_files():
    for name in DEPS:
        dist = importlib.metadata.distribution(name)
        for member in dist.files:
            path = member.as_posix()
            if ".." in member.parts or member.is_absolute() or "__pycache__" in member.parts:
                continue
            if member.suffix not in (".py", ".pem") and "licenses" not in member.parts:
                if "LICENSE" not in path and member.name != "METADATA":
                    continue
            if "dist-info" not in path and member.parts[0] not in (name, name+".py"):
                continue
            yield "packages/"+path, Path(dist.locate_file(member))


def runtime_files(runtime, windows):
    if windows:
        for f in runtime.iterdir():
            if f.suffix.lower() in (".dll", ".exe") or f.name == "LICENSE.txt":
                yield f
        yield from (runtime / "DLLs").glob("*.dll")
        yield from (runtime / "DLLs").glob("*.pyd")
        lib = runtime / "Lib"
    else:
        yield runtime / "bin" / "python3.12"
        yield runtime / "lib" / "libpython3.12.dylib"
        lib = runtime / "lib" / "python3.12"
        yield lib / "LICENSE.txt"
    for p in lib.rglob("*"):
        if not p.is_file() or p.is_symlink() or p.suffix not in (".py", ".so", ".txt"):
            continue
        if p.name == "LICENSE.txt" and not windows:
            continue
        if any(x in {"test", "tests", "site-packages", "ensurepip", "__pycache__",
                     "idlelib", "tkinter", "turtledemo", "venv"} for x in p.relative_to(lib).parts):
            continue
        if p.name.startswith(("_tkinter", "_test")):
            continue
        yield p


def get_cli(target, triple, filename):
    tgz = CACHE / (target+".tgz")
    with tgz.open("rb") as f:
        if hashlib.file_digest(f, "sha512").digest() != base64.b64decode(INTEGRITY[target]):
            raise ValueError(f"Unexpected npm package for {target}")
    with tarfile.open(tgz, "r:gz") as tar:
        part = tar.getmember(f"package/vendor/{triple}/bin/{filename}")
        if not part.isfile() or part.size > 600_000_000:
            raise ValueError("Unexpected CLI")
        return tar.extractfile(part).read()


def build(target, ico, icns):
    key, triple, name = LAYOUT[target]
    windows = target.startswith("win")
    runtime = RUNTIMES / f"cpython-{PY}-{key}-none"
    if (runtime/"BUILD").read_text().strip() != "20261110":
        raise ValueError("Unknown Python runtime build")
    filename = "codex.exe" if windows else "codex"
    out = (CACHE if windows else OUT) / name
    print(f"Packaging {out.name}", flush=True)
    root = "" if windows else "ResearchPilot.app/Contents/Resources/"
    seen = set()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        def put(name, data, *, executable=False, absolute=False):
            path = name if absolute else root + name
            if path.casefold() in seen or ".." in path.split("/") or path.startswith("/"):
                raise ValueError(path)
            seen.add(path.casefold())
            if isinstance(data, Path):
                data = data.read_bytes()
            info = zipfile.ZipInfo(path, (2026, 12, 29, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (0o100755 if executable else 0o100644) << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=3)

        put("bin/"+filename, get_cli(target, triple, filename), executable=True)
        for f in runtime_files(runtime, windows):
            put("runtime/"+f.relative_to(runtime).as_posix(), f, executable=f.suffix in
                {".exe", ".so", ".dylib"} or f.name == "python3.12")
        for path, f in module_files():
            put(path, f)
        for f in MODULES:
            put("live_review/"+f, PROJECT/"live_review"/f)
        for f in ("start.py", "welcome.html", "guide.txt"):
            put(f, HERE/f)
        for license_file in ("Codex-LICENSE.txt", "Codex-NOTICE.txt"):
            put("notices/"+license_file, CACHE/license_file)
        put("notices/Components.txt", (
            "ResearchPilot personal preview "+VERSION+"\n"
            "Codex CLI 0.180.0, unmodified standalone binary from @openai/codex, Apache 2.0.\n"
            f"https://registry.npmjs.org/@openai/codex/-/codex-0.180.0-{target}.tgz\n"
            "CPython 3.12.16, python-build-standalone 20261110 by Astral. Selected runtime files.\n"
            "https://github.com/astral-sh/python-build-standalone/releases/tag/20261110\n"
            "See LICENSE.txt in runtime or runtime/lib/python3.12 and licenses in packages.\n"
            + "\n".join(name+" "+importlib.metadata.version(name) for name in DEPS)
        ).encode())
        if windows:
            put("icon.ico", ico)
        else:
            put("ResearchPilot.icns", icns)
            info = dict(CFBundleName="ResearchPilot", CFBundleDisplayName="ResearchPilot",
                        CFBundleExecutable="ResearchPilot", CFBundleIconFile="ResearchPilot.icns",
                        CFBundleIdentifier="local.researchpilot.personal", CFBundlePackageType="APPL",
                        CFBundleShortVersionString=VERSION, CFBundleVersion="3", LSUIElement=True,
                        LSMinimumSystemVersion="11.0" if target.endswith("arm64") else "10.15",
                        NSHighResolutionCapable=True, CFBundleInfoDictionaryVersion="6.0")
            put("ResearchPilot.app/Contents/Info.plist", plistlib.dumps(info), absolute=True)
            put("ResearchPilot.app/Contents/MacOS/ResearchPilot", MAC, executable=True, absolute=True)
            put("使用说明.txt", HERE/"guide.txt", absolute=True)
    print(f"{len(seen)} files, {out.stat().st_size} bytes", flush=True)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    ico, icns = icons()
    (CACHE/"icon.ico").write_bytes(ico)
    (OUT/"使用说明.txt").write_bytes((HERE/"guide.txt").read_bytes())
    for platform in sys.argv[1:] or ("win32-x64",):
        build(platform, ico, icns)
