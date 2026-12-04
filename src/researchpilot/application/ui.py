"""Streamlit client for the localhost ResearchPilot API."""

import json
import os
import re

import httpx
import streamlit as st
from pydantic import TypeAdapter

from researchpilot.application.fixture import ASSESSMENT_NOTICE, DEMO_NOTICE, EXAMPLE_QUESTION, SNAPSHOT_NOTICE
from researchpilot.research_report import ResearchReport

_REPORT = TypeAdapter(ResearchReport)
_MESSAGES = {
    "academic_disabled": "Academic execution is disabled by the backend operator.",
    "academic_model_cache_unavailable": "The pinned local embedding model is unavailable.",
    "academic_credentials_required": "The backend needs academic and model credentials.",
    "academic_price_unknown": "The backend needs verified model pricing.",
    "academic_budget_insufficient": "The approved estimated budget cannot cover this run.",
    "academic_authorization_invalid": "This submission is outside the operator approval.",
    "academic_approval_suspended": "The backend approval was suspended after a usage overrun.",
    "academic_journal_unavailable": "The operator authorization journal is unavailable.",
    "academic_authorization_changed": "The operator authorization does not match the persisted grant.",
    "academic_input_bound_unverified": "The provider input token bound has not been verified.",
    "academic_second_run_approval_required": "The second run requires separate operator approval.",
    "academic_run_limit": "The approved run limit has been reached.",
    "invalid_research_request": "Check the question, publication years and source limit.",
    "research_capacity_reached": "The API is busy. Try again after the current run completes.",
}


class ClientError(Exception):
    """A fixed UI diagnostic for a failed submission or download."""


def request_run(payload: dict) -> tuple[dict, bytes, bytes]:
    # Trusted launch configuration can select a different loopback port.
    port = int(os.environ.get("RESEARCHPILOT_API_PORT", "8000"))
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}", trust_env=False,
        timeout=httpx.Timeout(210, connect=3),
    ) as client:
        response = client.post("/research", json=payload)
        if response.is_error:
            try:
                code = response.headers.get("X-ResearchPilot-Reason") or response.json()["error"]["code"]
                message = _MESSAGES.get(code)
            except (ValueError, TypeError, KeyError):
                message = None
            raise ClientError(message or f"The API returned HTTP {response.status_code}.")
        result = response.json()
        run_id = result["run_id"]
        if not isinstance(run_id, str) or re.fullmatch(r"[0-9a-f]{32}", run_id) is None:
            raise ValueError("Invalid run ID")
        report = _REPORT.validate_json(json.dumps(result["report"]), strict=True)
        if json.loads(report.to_json()) != result["report"] or result["usage"] != result["report"]["usage"]:
            raise ValueError("Inconsistent report")
        for key in ("candidate_count", "selected_count", "graph_elapsed_ms", "service_elapsed_ms"):
            if type(result[key]) not in (int, float) or not 0 <= result[key] < float("inf"):
                raise ValueError("Invalid run metrics")
        if report.execution is not None:
            if any(report.execution.get(key) != result[key] for key in (
                "mode", "graph_elapsed_ms", "service_elapsed_ms",
            )):
                raise ValueError("Inconsistent execution provenance")
            if (result["mode"] == "academic") != (report.assessment_source == "model"):
                raise ValueError("Inconsistent assessment provenance")
        for key in ("trace", "protocol_trace"):
            if not isinstance(result[key], list) or not all(isinstance(row, dict) for row in result[key]):
                raise ValueError("Invalid trace")
        if report.status not in ("complete", "partial", "failed"):
            raise ValueError("Invalid report status")
        markdown = client.get(f"/runs/{run_id}/report", params={"format": "markdown"})
        if markdown.status_code == 404:
            raise ClientError("This run is no longer stored. Submit the fixture again to download its report.")
        markdown.raise_for_status()
        exported = client.get(f"/runs/{run_id}/report", params={"format": "json"})
        if exported.status_code == 404:
            raise ClientError("This run is no longer stored. Submit the fixture again to download its report.")
        exported.raise_for_status()
        if not markdown.text.startswith("# ResearchPilot report\n") or exported.json() != result["report"]:
            raise ValueError("Inconsistent exports")
        return result, markdown.content, exported.content


def _records(rows: list[dict]) -> None:
    if not rows:
        st.text("None")
    for row in rows:
        st.text("\n".join(f"{key.replace('_', ' ')}  {value}" for key, value in row.items()))


def show_result(downloads: tuple[dict, bytes, bytes]) -> None:
    result, markdown, exported = downloads
    report = result["report"]
    status = report["status"]
    if status == "complete":
        st.success("Complete")
    elif status == "partial":
        st.warning("Partial")
    else:
        st.error("Failed")
    st.text(f"Termination  {report['termination']}")
    st.text(report["question"])
    st.caption(f"Assessment source · {report['assessment_source']}")
    if report["assessment_source"] == "scripted":
        st.caption(ASSESSMENT_NOTICE)
    findings, evidence, details, trace = st.tabs(("Findings", "Evidence", "Run details", "Execution trace"))
    with findings:
        st.subheader("Research plan and findings")
        for objective in report["plan"]:
            st.text(f"{objective['id']}  {objective['objective']}")
            _records([claim for claim in report["findings"] if claim["subquestion_id"] == objective["id"]])
        st.subheader("Missing objectives")
        st.text(", ".join(report["missing_subquestions"]) or "None")
        st.subheader("Limitations")
        for limitation in report["limitations"]:
            st.text(limitation)
    with evidence:
        st.subheader("Verified evidence ledger")
        st.caption(SNAPSHOT_NOTICE)
        for item in report["evidence"]:
            st.text(item["evidence_id"])
            st.code(item["excerpt"], language=None, wrap_lines=True)
            _records([{key: value for key, value in item.items() if key not in ("evidence_id", "excerpt")}])
        if not report["evidence"]:
            st.text("None")
        st.subheader("References")
        _records(report["references"])
        st.subheader("Quarantined sources")
        _records(report["source_issues"])
    with details:
        st.subheader("Search history")
        _records(report["search_history"])
        st.subheader("Actual usage")
        _records([{"mode": result["mode"], **result["usage"]}])
        if report.get("execution"):
            _records([report["execution"]])
        _records([{key: result[key] for key in (
            "run_id", "candidate_count", "selected_count", "graph_elapsed_ms", "service_elapsed_ms",
        )}])
    with trace:
        st.subheader("Graph")
        _records(result["trace"])
        st.subheader("MCP protocol")
        _records(result["protocol_trace"])
    columns = st.columns(2)
    for column, extension, content, mime in (
        (columns[0], "md", markdown, "text/markdown"),
        (columns[1], "json", exported, "application/json"),
    ):
        column.download_button(
            f"Download {'Markdown' if extension == 'md' else 'JSON'}", content,
            f"researchpilot-{result['run_id']}.{extension}", mime, on_click="ignore",
        )


def main() -> None:
    st.set_page_config(page_title="ResearchPilot", layout="wide")
    st.title("ResearchPilot")
    st.info(DEMO_NOTICE)
    with st.form("research"):
        question = st.text_area("Research question", value=EXAMPLE_QUESTION, max_chars=1000)
        columns = st.columns(3)
        year_from = columns[0].number_input("From year", min_value=1000, max_value=2100, value=None)
        year_to = columns[1].number_input("Through year", min_value=1000, max_value=2100, value=None)
        max_papers = columns[2].number_input("Maximum sources", min_value=1, max_value=20, value=2)
        mode = st.selectbox("Execution mode", options=("normal", "research", "partial", "academic"))
        submitted = st.form_submit_button("Run research", type="primary")
    if submitted:
        st.session_state.pop("result", None)
        st.session_state.pop("request_error", None)
        try:
            with st.spinner("Running the offline fixture workflow…", show_time=True):
                st.session_state.result = request_run({
                    "question": question, "year_from": year_from, "year_to": year_to,
                    "max_papers": max_papers, "mode": mode,
                })
        except ClientError as exc:
            st.session_state.request_error = str(exc)
        except httpx.TimeoutException:
            st.session_state.request_error = "The API request timed out."
        except httpx.HTTPError:
            st.session_state.request_error = "The local API is unavailable or the report download failed."
        except (ValueError, TypeError, KeyError, AttributeError):
            st.session_state.request_error = "The local API returned unexpected data."
    if "request_error" in st.session_state:
        st.error(st.session_state.request_error)
    if "result" in st.session_state:
        show_result(st.session_state.result)


if __name__ == "__main__":
    main()
