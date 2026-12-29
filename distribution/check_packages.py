"""Read-only validation of the real payloads, with optional installed-file checks."""
import hashlib
import os
import plistlib
import stat
import struct
import sys
import zipfile
from pathlib import Path, PurePosixPath

from build import CACHE, HERE, LAYOUT, MODULES, OUT, PROJECT, get_cli


def require(test, message):
    if not test:
        raise ValueError(message)


def audit(target, installed=None):
    _, triple, name = LAYOUT[target]
    win = target == "win32-x64"
    prefix = "" if win else "ResearchPilot.app/Contents/Resources/"
    exe = "codex.exe" if win else "codex"
    package = (CACHE if win else OUT) / name
    with zipfile.ZipFile(package) as z:
        names = z.namelist()
        require(len(set(names)) == len(names), "Duplicate archive name")
        require(all(not PurePosixPath(f).is_absolute() and ".." not in f.split("/") for f in names),
                "Bad archive path")
        require({prefix+"live_review/"+f for f in MODULES} ==
                {n for n in names if n.startswith(prefix+"live_review/")}, "Unexpected modules")
        for f in MODULES:
            require(z.read(prefix+"live_review/"+f) == (PROJECT/"live_review"/f).read_bytes(), f)
        for f in ("start.py", "welcome.html", "guide.txt"):
            require(z.read(prefix+f) == (HERE/f).read_bytes(), f)
        require(prefix+"packages/certifi/cacert.pem" in names, "CA bundle missing")
        require(sum(".dist-info/" in n and "LICENSE" in n for n in names) >= 7, "Check licenses")
        for name in names:
            path = PurePosixPath(name)
            require(not stat.S_ISLNK(z.getinfo(name).external_attr >> 16), "Link found")
            require(not {".codex", ".git", ".env", ".venv", "__pycache__", "auth.json", "config.toml",
                         "report.json", "report.html", "report.md", "report.csv", "report.ris"} &
                    set(path.parts), "Private or generated file found")
            binary = z.read(name)  # forces CRC check
            for needle in (str(PROJECT.parent), str(Path.home()), os.environ.get("USERNAME", "")):
                if len(needle) >= 4:
                    require(needle.encode() not in binary and needle.encode("utf-16le") not in binary,
                            "Machine-specific content found in " + name)
            if win and installed:
                require((installed/name).read_bytes() == binary, "Installed file differs: "+name)
            del binary
        source = get_cli(target, triple, exe)
        require(hashlib.sha256(z.read(prefix+"bin/"+exe)).digest() == hashlib.sha256(source).digest(),
                "Packaged CLI differs from upstream")
        if not win:
            app = "ResearchPilot.app/Contents/"
            info = plistlib.loads(z.read(app+"Info.plist"))
            entry = app+"MacOS/"+info["CFBundleExecutable"]
            require(b"\r" not in z.read(entry) and b"python3.12" in z.read(entry), "Bad launcher")
            require(prefix+info["CFBundleIconFile"] in names, "Missing icon")
            for f in (entry, prefix+"runtime/bin/python3.12", prefix+"bin/codex"):
                require((z.getinfo(f).external_attr >> 16) & 0o111 == 0o111, "Execute permission missing")
            for f in ("runtime/bin/python3.12", "runtime/lib/libpython3.12.dylib", "bin/codex"):
                with z.open(prefix+f) as raw:
                    magic, cpu = struct.unpack("<II", raw.read(8))
                require(magic == 0xFEEDFACF and cpu == (0x0100000C if "arm64" in target else 0x01000007),
                        "Mach-O architecture mismatch")
        print(target, "verified", len(names), "files", flush=True)


if __name__ == "__main__":
    for platform in sys.argv[2:] or ("win32-x64",):
        audit(platform, Path(sys.argv[1]) if len(sys.argv) > 1 else None)
