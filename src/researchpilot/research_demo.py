"""Run the Day 5 workflow with scripted adapters, stdio MCP and local Chroma."""

import argparse
import asyncio
import json
import tempfile
from dataclasses import asdict
from pathlib import Path

from .config import load_settings
from .embeddings import FakeEmbedding
from .mcp_integration.client import MCPAcademicProvider
from .mcp_integration.contracts import SEARCH, registry_for
from .providers import ProviderError
from .research_graph import Dependencies, ResearchRun, run_research
from .research_report import AssessmentSource, Claim, Subquestion
from .retrieval import ChromaEvidenceStore, Evidence
from .schemas import InvestigationContext, Message, ModelReply, ResearchRequest, ToolCall, ToolResult
from .tools import RETRIEVE_NAME, ToolRegistry


class ScriptedPlanner:
    uses_model = False

    async def plan(self, request: ResearchRequest) -> tuple[str, ...]:
        return ("Find the sparse fixture's reported rank.", "Find the dense fixture's reported rank.")


class ScriptedAssessor:
    uses_model = False
    source: AssessmentSource = "scripted"

    async def assess(
        self, plan: tuple[Subquestion, ...], answer: str, evidence: tuple[Evidence, ...],
    ) -> tuple[Claim, ...]:
        claims = []
        for item in evidence:
            for question in plan:
                setup = "sparse" if "sparse" in question.objective else "dense"
                if f"{setup} setup ranked" in item.excerpt:
                    claims.append(Claim(question.id, item.excerpt, (item.evidence_id,), "supported"))
        return tuple(claims)


class ScriptedInvestigator:
    def __init__(self, registry: ToolRegistry, scenario: str) -> None:
        self.tool_registry = registry
        self.scenario = scenario

    async def complete(self, messages: tuple[Message, ...]) -> ModelReply:
        last = messages[-1]
        if isinstance(last, InvestigationContext):
            # Even a repeated planning message reflects validated gaps from the verifier.
            past_search = any(isinstance(item, ModelReply) and item.calls for item in messages)
            if not past_search:
                query = "retrieval" if self.scenario == "normal" else "sparse"
            else:
                query = "dense" if self.scenario == "research" and "q2" in last.missing_subquestions else "absent"
            name, args = SEARCH, {"query": query, "limit": 2}
        elif isinstance(last, ToolResult) and last.papers and not last.error:
            paper_ids = [paper.paper_id for paper in last.papers if paper.abstract]
            if not paper_ids:
                return ModelReply(answer="The search returned metadata only.")
            name, args = RETRIEVE_NAME, {"query": "reported target rank", "paper_ids": paper_ids, "k": 2}
        elif isinstance(last, ToolResult):
            answer = "Inspect the returned fixture excerpts." if last.retrieval else "No evidence was returned."
            return ModelReply(answer=answer)
        else:
            raise ProviderError("Unexpected replay turn")
        if name not in self.tool_registry:
            raise ProviderError("Missing replay tool")
        return ModelReply(calls=(ToolCall(f"demo-{len(messages)}", name, json.dumps(args)),))


async def demo(scenario: str) -> ResearchRun:
    provider = MCPAcademicProvider()
    with tempfile.TemporaryDirectory(prefix="researchpilot-graph-") as directory:
        store = ChromaEvidenceStore(Path(directory), FakeEmbedding(), "synthetic")
        async with provider.connect():
            registry = registry_for(provider, provider.mode, evidence=store)
            dependencies = Dependencies(
                ScriptedInvestigator(registry, scenario), ScriptedPlanner(), ScriptedAssessor(), registry, store,
            )
            return await run_research(
                ResearchRequest("What ranks do the fictional sparse and dense setups report?", max_papers=2),
                dependencies, load_settings({}),
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=("normal", "research", "partial"))
    scenario = parser.parse_args().scenario
    run = asyncio.run(demo(scenario))
    print("Synthetic data and scripted model and assessment adapters")
    for event in run.trace:
        print(json.dumps(asdict(event)))
    print(json.dumps({
        "candidate_count": run.candidate_count, "selected_count": run.selected_count, "elapsed_ms": run.elapsed_ms,
    }))
    print(run.report.to_json())
    if run.report.status != ("partial" if scenario == "partial" else "complete"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
