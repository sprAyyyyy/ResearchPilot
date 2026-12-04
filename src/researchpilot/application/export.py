"""Markdown serialization of an already accepted report."""

import json

from .service import StoredRun


def _literal(value: object) -> str:
    if isinstance(value, str):
        value = value.replace("\r", "\\r")
    else:
        value = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
    # Markdown indented blocks keep HTML, links, fence markers and headings inert.
    return "\n".join("    " + line for line in value.split("\n"))


def markdown(result: StoredRun) -> bytes:
    report = result.run.report.to_dict()
    sections = [
        "# ResearchPilot report", f"Run ID `{result.run_id}`",
        ("Academic research with model assessment." if result.mode == "academic"
         else "Offline synthetic fixture demo with scripted assessment."),
    ]
    for key, value in report.items():
        sections.append("## " + key.replace("_", " ").capitalize())
        if isinstance(value, tuple):
            if not value:
                sections.append("None.")
            for record in value:
                if isinstance(record, dict):
                    sections.append("\n".join(
                        _literal(f"{field} =") + "\n" + _literal(content)
                        for field, content in record.items()
                    ))
                else:
                    sections.append(_literal(record))
        elif isinstance(value, dict):
            sections.append(_literal(value))
        else:
            sections.append(_literal(value))
    return ("\n\n".join(sections) + "\n").encode("utf-8")
