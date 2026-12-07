"""Controlled local-document inputs for the academic evidence-first workflow."""

import json
import re
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from time import monotonic

from .documents import LocalPDFBinding, validate_paper_id
from .full_text import MAX_PARSE_SECONDS, PDFError, PDFLimits, parse_local_pdf
from .retrieval import ChromaEvidenceStore

MIXED_WORKFLOW = "day07m_academic_mixed_v1"
MAX_BINDINGS = 20


@dataclass(frozen=True, slots=True)
class AcademicLocalPDF:
    directory: Path
    filename: str
    binding: LocalPDFBinding
    rights_evidence: str
    cloud_excerpt_approved: bool = False

    def __post_init__(self) -> None:
        validate_paper_id(self.binding.paper_id, "academic")
        if (
            self.binding.corpus != "academic" or self.binding.location != self.filename
            or not re.fullmatch(r"[^/\\\x00-\x1f]+\.pdf", self.filename, flags=re.IGNORECASE)
            or not self.directory.is_absolute()
        ):
            raise ValueError("Expected an academic binding and an approved local PDF path")

    def import_into(self, store: ChromaEvidenceStore, deadline: float) -> tuple[int, int]:
        if (
            self.cloud_excerpt_approved is not True or not self.rights_evidence.strip()
            or not self.binding.access.permits_local_import or self.binding.access.redistribution != "permitted"
            or not self.binding.access.license
            or self.binding.access.license.strip().casefold() in ("", "unknown", "unspecified", "restricted")
        ):
            raise PDFError("academic_excerpt_not_authorized")
        store.check_full_text_binding(self.binding)
        seconds = min(MAX_PARSE_SECONDS, deadline - monotonic())
        if seconds <= 0:
            raise PDFError("parse_timeout")
        pdf = parse_local_pdf(
            self.directory, self.filename, PDFLimits(seconds=seconds), expected_sha256=self.binding.expected_pdf_sha256,
        )
        if monotonic() >= deadline:
            raise PDFError("parse_timeout")
        chunks = store.ingest_full_text(self.binding, pdf)
        if not chunks:
            raise PDFError("insufficient_text")
        return len(pdf.pages), len(chunks)


@dataclass(frozen=True, slots=True)
class AcademicMixedEvidence:
    bindings: tuple[AcademicLocalPDF, ...]
    authorized: bool = False
    trusted_offline_fixtures: bool = False

    def __post_init__(self) -> None:
        if type(self.bindings) is not tuple or not 1 <= len(self.bindings) <= MAX_BINDINGS or any(
            type(item) is not AcademicLocalPDF for item in self.bindings
        ):
            raise ValueError("Expected bounded academic PDF bindings")
        if len({(item.binding.paper_id, item.binding.slot) for item in self.bindings}) != len(self.bindings):
            raise ValueError("Duplicate academic PDF binding")

    @property
    def binding_sha256(self) -> str:
        data = json.dumps([asdict(item) for item in self.bindings], sort_keys=True, default=str)
        return sha256(data.encode("utf-8")).hexdigest()
