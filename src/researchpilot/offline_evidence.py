"""Explicit operator entry point for fictional local PDF research fixtures."""

from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from .documents import LocalPDFBinding, validate_paper_id
from .embeddings import FakeEmbedding
from .full_text import parse_local_pdf
from .local_work import local_work_scope
from .providers import OpenAIProvider
from .retrieval import ChromaEvidenceStore

if TYPE_CHECKING:
    from collections.abc import Callable

    from .config import Settings
    from .research_graph import Dependencies, ResearchRun
    from .schemas import ResearchRequest

MAX_LOCAL_IMPORTS = 2
MAX_FIXTURE_BINDINGS = 20


@dataclass(frozen=True, slots=True)
class LocalFixturePDF:
    directory: Path
    filename: str
    binding: LocalPDFBinding

    def __post_init__(self) -> None:
        validate_paper_id(self.binding.paper_id, "synthetic")
        if self.binding.corpus != "synthetic" or self.binding.location != self.filename:
            raise ValueError("Expected a synthetic fixture binding and a local filename")

    def import_into(self, store: ChromaEvidenceStore) -> tuple[int, int]:
        store.check_full_text_binding(self.binding)
        pdf = parse_local_pdf(self.directory, self.filename, expected_sha256=self.binding.expected_pdf_sha256)
        chunks = store.ingest_full_text(self.binding, pdf)
        return len(pdf.pages), len(chunks)


async def run_mixed_fixture_research(
    request: "ResearchRequest", settings: "Settings", fixtures: tuple[LocalFixturePDF, ...],
    configure: "Callable[[ChromaEvidenceStore], Dependencies]", *, authorized: bool = False,
) -> "ResearchRun":
    """Run trusted, offline fixture adapters in a new synthetic index owned by this run."""
    from .research_graph import run_research

    if authorized is not True or type(fixtures) is not tuple or not 1 <= len(fixtures) <= MAX_FIXTURE_BINDINGS:
        raise ValueError("Explicit local fixture authorization and bounded bindings required")
    if settings.openai_api_key or settings.openalex_api_key or settings.allow_cloud_private_input:
        raise ValueError("Offline fixture settings must exclude live credentials and cloud private input")
    keys = {(fixture.binding.paper_id, fixture.binding.slot) for fixture in fixtures}
    if len(keys) != len(fixtures):
        raise ValueError("Duplicate fixture binding")
    with TemporaryDirectory(prefix="researchpilot-mixed-fixtures-") as directory:
        with closing(ChromaEvidenceStore(Path(directory), FakeEmbedding(), "synthetic", full_text=True)) as store:
            async with local_work_scope():
                dependencies = configure(store)
                if dependencies.store is not store:
                    raise ValueError("Mixed evidence requires the temporary fixture store")
                adapters = (dependencies.model, dependencies.planner, dependencies.assessor, dependencies.evidence_roles)
                if any(isinstance(adapter, OpenAIProvider) or isinstance(getattr(adapter, "provider", None), OpenAIProvider)
                       for adapter in adapters):
                    raise ValueError("Use offline fixture adapters for mixed evidence")
                return await run_research(
                    request, replace(dependencies, scientific_discovery=True, preserve_provider_rank=True),
                    settings, _local_fixtures=fixtures,
                )
