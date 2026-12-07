"""Offline PDF extraction and access provenance. No network acquisition."""

import errno
import hashlib
import ipaddress
import math
import os
import re
import stat
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryFile
from time import monotonic
from typing import Literal, Protocol
from urllib.parse import urlsplit

PARSER = "poppler-pdftotext"
NORMALIZATION = "utf8-lf-page-v1"
MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_CHARS = 100_000
MAX_PARSE_SECONDS = 30
MAX_DOCUMENTS = 2
MAX_CHUNKS = 256
_PDFINFO = "/usr/bin/pdfinfo"
_PDFTOTEXT = "/usr/bin/pdftotext"
_PRLIMIT = "/usr/bin/prlimit"
AccessBasis = Literal["permitted_open", "authorized_local", "unknown", "restricted"]
Rights = Literal["permitted", "unknown", "restricted"]
LocationOrigin = Literal["publisher", "repository", "academic_metadata", "local_import"]


@dataclass(frozen=True, slots=True)
class FullTextAccess:
    basis: AccessBasis
    bibliographic_open_access: bool | None = None
    location_available: bool | None = None
    usage: Rights = "unknown"
    redistribution: Rights = "unknown"
    license: str | None = None

    def __post_init__(self) -> None:
        if (self.basis not in ("permitted_open", "authorized_local", "unknown", "restricted")
                or self.usage not in ("permitted", "unknown", "restricted")
                or self.redistribution not in ("permitted", "unknown", "restricted")):
            raise ValueError("Unknown full-text access classification")

    @property
    def permits_local_import(self) -> bool:
        return self.basis in ("authorized_local", "permitted_open") and self.usage == "permitted"


@dataclass(frozen=True, slots=True)
class FullTextLocation:
    location: str
    origin: LocationOrigin
    access: FullTextAccess


class FullTextResolver(Protocol):
    def resolve(self, paper_id: str) -> tuple[FullTextLocation, ...]: ...


def approved_network_host(location: FullTextLocation, approved_hosts: frozenset[str]) -> str:
    """Validate a proposed location only. The future transport must enforce its peer."""
    url = location.location
    if (location.origin not in ("publisher", "repository", "academic_metadata")
            or location.access.basis != "permitted_open" or location.access.usage != "permitted"
            or location.access.location_available is not True
            or not url.isascii() or len(url) > 2048 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url)
            or "\\" in url):
        raise ValueError("Unapproved full-text location")
    parts = urlsplit(url)
    host = parts.hostname
    if (parts.scheme != "https" or host is None or host not in approved_hosts
            or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*", host)
            or parts.netloc not in (host, f"{host}:443") or parts.fragment):
        raise ValueError("Unapproved full-text destination")
    return host


def require_public_peer(resolved: Sequence[str], connected: str) -> None:
    """Require public DNS answers and a peer from the same vetted address set."""
    addresses = {ipaddress.ip_address(value) for value in resolved}
    peer = ipaddress.ip_address(connected)
    if peer not in addresses or any(
        not ip.is_global or ip.is_multicast or ip.is_reserved
        or (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local)
        for ip in addresses
    ):
        raise ValueError("Unapproved full-text network peer")


class PDFError(ValueError):
    """A bounded parse failure with a stable, credential-free reason."""


@dataclass(frozen=True, slots=True)
class PDFLimits:
    bytes: int = MAX_BYTES
    pages: int = MAX_PAGES
    characters: int = MAX_CHARS
    seconds: float = MAX_PARSE_SECONDS

    def __post_init__(self) -> None:
        if any(type(value) is not int or not 1 <= value <= maximum for value, maximum in (
            (self.bytes, MAX_BYTES), (self.pages, MAX_PAGES), (self.characters, MAX_CHARS),
        )) or type(self.seconds) not in (float, int) or not math.isfinite(self.seconds) or not 0 < self.seconds <= MAX_PARSE_SECONDS:
            raise ValueError("Invalid PDF limits")


@dataclass(frozen=True, slots=True)
class PDFPage:
    number: int
    text: str

    @property
    def status(self) -> Literal["text", "empty"]:
        return "text" if self.text.strip() else "empty"


@dataclass(frozen=True, slots=True)
class ParsedPDF:
    pdf_sha256: str
    text_sha256: str
    parser_version: str
    pages: tuple[PDFPage, ...]

    @property
    def status(self) -> Literal["text", "insufficient_text"]:
        return "text" if any(page.status == "text" for page in self.pages) else "insufficient_text"


def page_text_sha256(pages: Sequence[PDFPage]) -> str:
    # U+000C is reserved for the Poppler physical-page delimiter.
    return hashlib.sha256("\f".join(page.text for page in pages).encode("utf-8")).hexdigest()


def _read_pdf(directory: Path, filename: str, limit: int) -> bytes:
    if not re.fullmatch(r"[^/\\\x00-\x1f]+\.pdf", filename, flags=re.IGNORECASE):
        raise PDFError("invalid_path")
    try:
        if not directory.is_absolute() or ".." in directory.parts:
            raise PDFError("invalid_directory")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        root = os.open(directory.anchor, flags)
        try:
            for component in directory.parts[1:]:
                try:
                    child = os.open(component, flags, dir_fd=root)
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise PDFError("invalid_directory") from None
                    raise
                os.close(root)
                root = child
            fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
            with os.fdopen(fd, "rb") as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise PDFError("invalid_file_type")
                if info.st_size > limit:
                    raise PDFError("pdf_size_limit")
                data = handle.read(limit + 1)
        finally:
            os.close(root)
    except OSError:
        raise PDFError("inaccessible_pdf") from None
    if len(data) > limit:
        raise PDFError("pdf_size_limit")
    if not data.startswith(b"%PDF-"):
        raise PDFError("invalid_pdf_header")
    return data


def _command(program: str, args: list[str], data: bytes, deadline: float, limit: int) -> str:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise PDFError("parse_timeout")
    # Regular files let the kernel enforce output bounds before Python reads anything.
    with TemporaryFile() as output, TemporaryFile() as errors:
        try:
            result = subprocess.run(
                [_PRLIMIT, f"--fsize={limit}", "--as=536870912", "--core=0", "--",
                 program, *args],
                input=data, stdout=output, stderr=errors, timeout=remaining, check=False,
                env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
            )
        except subprocess.TimeoutExpired:
            raise PDFError("parse_timeout") from None
        except OSError:
            raise PDFError("parser_unavailable") from None
        if output.tell() >= limit or errors.tell() >= limit:
            raise PDFError("parser_output_limit")
        output.seek(0)
        errors.seek(0)
        diagnostics = errors.read()
        if result.returncode:
            if b"password" in diagnostics.lower():
                raise PDFError("encrypted_pdf")
            if result.returncode == 127:
                raise PDFError("parser_unavailable")
            raise PDFError("parser_failed")
        if b"Syntax Error" in diagnostics or b"Syntax Warning" in diagnostics:
            raise PDFError("parser_diagnostic")
        content = diagnostics if args == ["-v"] else output.read()
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        raise PDFError("invalid_parser_encoding") from None


def parse_local_pdf(
    directory: Path, filename: str, limits: PDFLimits = PDFLimits(), *, expected_sha256: str | None = None,
) -> ParsedPDF:
    """Parse one trusted-directory input. Reject the whole PDF on page/parse errors."""
    deadline = monotonic() + limits.seconds
    data = _read_pdf(directory, filename, limits.bytes)
    digest = _pdf_identity(data, expected_sha256)
    return _extract_pdf(data, digest, limits, deadline)


def _pdf_identity(data: bytes, expected_sha256: str | None) -> str:
    digest = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise PDFError("pdf_identity_mismatch")
    return digest


def _extract_pdf(data: bytes, digest: str, limits: PDFLimits, deadline: float) -> ParsedPDF:
    version = _command(_PDFTOTEXT, ["-v"], b"", deadline, 8192)
    version_match = re.search(r"^pdftotext version ([0-9][0-9.]+)$", version, re.MULTILINE)
    if version_match is None:
        raise PDFError("unknown_parser_version")
    info = _command(_PDFINFO, ["-"], data, deadline, 32_768)
    encryption = re.findall(r"^Encrypted:[ \t]+(yes|no)\b", info, re.MULTILINE)
    if encryption != ["no"]:
        raise PDFError("encrypted_or_unknown_pdf")
    counts = re.findall(r"^Pages:[ \t]+([0-9]{1,9})[ \t]*$", info, re.MULTILINE)
    if len(counts) != 1 or not 1 <= int(counts[0]) <= limits.pages:
        raise PDFError("pdf_page_limit")
    count = int(counts[0])
    text = _command(_PDFTOTEXT, ["-f", "1", "-l", str(count), "-enc", "UTF-8", "-eol", "unix", "-", "-"],
                    data, deadline, limits.characters * 4 + MAX_PAGES + 1)
    values = text.split("\f")
    if len(values) != count + 1 or values[-1]:
        raise PDFError("invalid_page_mapping")
    pages = tuple(PDFPage(number, value) for number, value in enumerate(values[:-1], 1))
    if sum(len(page.text) for page in pages) > limits.characters:
        raise PDFError("pdf_text_limit")
    return ParsedPDF(digest, page_text_sha256(pages), version_match[1], pages)
