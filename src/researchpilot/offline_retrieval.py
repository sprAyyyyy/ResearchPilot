"""Run-local retrieval reuse for the fictional abstract graph."""

from dataclasses import dataclass, replace

from .schemas import ResearchRequest
from .tools import ToolRegistry


class OfflineRetrievalRegistry(ToolRegistry):
    """Bind the normal fixture retrieval contract to the graph's own revision source."""

    def __init__(self, *, fixture_search, evidence):
        if evidence.corpus != "synthetic" or evidence.full_text_enabled:
            raise ValueError("Offline retrieval requires fictional abstracts")
        super().__init__(fixture_search=fixture_search, evidence=evidence)
        self.evidence_store = evidence


@dataclass(frozen=True, slots=True)
class RetrievalIdentity:
    query: str
    paper_ids: tuple[str, ...]
    k: int
    request: ResearchRequest
    corpus: str
    backend_id: int
    eligible: tuple[str, ...]
    revision: str


def _revision(store, eligible):
    try:
        revision = store.corpus_revision(eligible)
    except Exception:
        return None
    return revision if isinstance(revision, str) and revision else None


class RetrievalReuse:
    def __init__(self, limit):
        self.limit = limit
        self.results = {}

    def lookup(self, store, state, args, eligible, call_id, validate):
        revision = _revision(store, eligible)
        if revision is None:
            return None, None
        identity = RetrievalIdentity(args.query, tuple(args.paper_ids), args.k, state["request"], store.corpus, id(store), eligible, revision)
        cached = self.results.get(identity)
        if cached is not None:
            try:
                current = validate(state, store, cached.retrieval.evidence)
            except Exception:
                current = ()
            if current == cached.retrieval.evidence and _revision(store, eligible) == revision:
                return identity, replace(cached, call_id=call_id)
            self.results.pop(identity)
        return identity, None

    def remember(self, store, identity, result):
        if len(self.results) < self.limit and _revision(store, identity.eligible) == identity.revision:
            self.results[identity] = result


def evidence_novelty(proposed, validated, accepted, ledger):
    accepted_ids = {item.evidence_id for item in accepted}
    prior_ids = None if ledger is None else {item.evidence_id for item in ledger}
    new = None if prior_ids is None else accepted_ids - prior_ids
    repeated = None if prior_ids is None else accepted_ids & prior_ids
    return {
        "proposed": proposed, "validated": len(validated), "accepted": len(accepted_ids),
        "new": None if new is None else len(new),
        "repeated": None if repeated is None else len(repeated),
        "new_evidence_ids": None if new is None else tuple(sorted(new)),
        "repeated_evidence_ids": None if repeated is None else tuple(sorted(repeated)),
        "rejected": proposed - len(accepted),
    }
