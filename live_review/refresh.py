"""Re-run the saved queries of a trusted local export. Fetch all evidence anew."""
import argparse
import json
from datetime import datetime
from pathlib import Path

from .broad import valid_phrase
from .disciplines import validate_settings
from .engine import investigate, strings
from .exports import html, library_csv, markdown, ris
from .literature import valid_query


def refresh(previous, log):
    question = previous["question"]
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000:
        raise ValueError("Invalid research question")
    discipline, focus = validate_settings(previous.get("discipline", "biomed"), previous.get("focus", ""))
    queries = previous["queries"]
    if not isinstance(queries, list) or not 1 <= len(queries) <= 7:
        raise ValueError("Invalid prior query plan")
    searches = []
    for row in queries:
        provider, query = row.get("provider", "Europe PMC"), row["query"]
        if provider == "Europe PMC":
            if not valid_query(query):
                raise ValueError("Invalid PubMed query")
        elif provider not in ("Crossref", "OpenAlex") or not valid_phrase(query) or discipline == "biomed":
            raise ValueError("Invalid academic search")
        searches.append(dict(provider=provider, query=query, abstract_only=row.get("abstract_only") is True))
    terms = [t for t in strings(previous["terms"], 6) if 2 <= len(t) <= 60]
    if any(row.get("kind") == "pdf" for row in previous.get("documents", [])):
        raise ValueError("This run used local files. Reattach them in the workbench for a fresh review.")
    return investigate(question, log, discipline=discipline, focus=focus, deep=previous.get("deep_review") is True,
                       saved={"searches": searches, "terms": terms})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="Your own public-question JSON export")
    parser.add_argument("destination", type=Path, help="New output directory")
    args = parser.parse_args()
    if args.destination.exists():
        parser.error("Use a new destination, prior runs are kept intact.")
    events = []

    def log(message):
        events.append(dict(at=datetime.now().strftime("%H:%M:%S"), message=message))
        print(message, flush=True)

    previous = json.loads(args.export.read_text(encoding="utf-8"))
    result = refresh(previous, log)
    result.update(events=events, plan_origin=previous.get("generated_at"), mode="live_query_refresh")
    files = {"html": html(result), "md": markdown(result),
             "csv": library_csv(result), "ris": ris(result),
             "json": json.dumps(result, ensure_ascii=False, indent=2)}
    args.destination.mkdir()
    for extension, data in files.items():
        (args.destination / f"report.{extension}").write_text(data, encoding="utf-8", newline="")


if __name__ == "__main__":
    main()
