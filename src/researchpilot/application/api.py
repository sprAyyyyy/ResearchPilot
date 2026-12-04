"""Local-only FastAPI entry point for the offline fixture application."""

import asyncio
import json
from importlib.resources import files

from fastapi import FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from ..schemas import ResearchRequest
from .academic import AcademicUnavailable
from .export import markdown
from .fixture import DEMO_NOTICE, Mode
from .service import CapacityReached, ResearchService

MAX_BODY_BYTES = 16_384


class ResearchInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    question: str = Field(min_length=1, max_length=1000)
    year_from: int | None = Field(default=None, ge=1000, le=2100)
    year_to: int | None = Field(default=None, ge=1000, le=2100)
    max_papers: int = Field(default=5, ge=1, le=20)
    mode: Mode = "normal"

    def to_domain(self) -> ResearchRequest:
        return ResearchRequest(self.question, self.year_from, self.year_to, self.max_papers)

    @model_validator(mode="after")
    def validate_domain(self):
        self.question.encode("utf-8")
        self.to_domain()
        return self


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate field")
    return fields


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code}}, status_code=status)


def _reject_constant(_value: str):
    raise ValueError("Non-JSON number")


async def _on_connection(request: Request, service: ResearchService, submission: ResearchInput):
    async def wait_for_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    run = asyncio.create_task(service.research(submission.to_domain(), submission.mode))
    disconnected = asyncio.create_task(wait_for_disconnect())
    try:
        await asyncio.wait((run, disconnected), return_when=asyncio.FIRST_COMPLETED)
        if run.done():
            return JSONResponse(run.result().to_dict())
        disconnected.result()
        return _error(499, "client_disconnected")
    finally:
        for task in (run, disconnected):
            if not task.done():
                task.cancel()
        await asyncio.gather(run, disconnected, return_exceptions=True)


def create_app(service: ResearchService | None = None) -> FastAPI:
    service = service if service is not None else ResearchService()
    app = FastAPI(title="ResearchPilot", description=DEMO_NOTICE, docs_url=None, redoc_url=None)

    @app.get("/swagger-assets/{name}", include_in_schema=False)
    async def swagger_asset(name: str):
        if name not in ("swagger-ui-bundle.js", "swagger-ui.css", "favicon-32x32.png"):
            return _error(404, "not_found")
        return FileResponse(str(files("swagger_ui").joinpath("static", name)))

    @app.get("/docs", include_in_schema=False)
    async def docs():
        return get_swagger_ui_html(
            openapi_url="/openapi.json", title="ResearchPilot API",
            swagger_js_url="/swagger-assets/swagger-ui-bundle.js",
            swagger_css_url="/swagger-assets/swagger-ui.css",
            swagger_favicon_url="/swagger-assets/favicon-32x32.png",
            swagger_ui_parameters={"validatorUrl": None},
        )

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException):
        return _error(exc.status_code, "not_found" if exc.status_code == 404 else "http_error")

    @app.get("/health")
    async def health():
        return {"status": "ok", "execution": "academic_enabled" if service.academic_enabled else "offline_synthetic"}

    @app.post("/research", openapi_extra={"requestBody": {
        "required": True, "content": {"application/json": {"schema": ResearchInput.model_json_schema()}},
    }})
    async def research(request: Request):
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            return _error(415, "json_required")
        body = bytearray()
        try:
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY_BYTES:
                    return _error(413, "body_too_large")
                body.extend(chunk)
            payload = json.loads(
                body.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_reject_constant,
            )
        except (ValueError, RecursionError, ClientDisconnect):
            return _error(400, "malformed_json")
        try:
            submission = ResearchInput.model_validate(payload)
        except ValueError:
            return _error(422, "invalid_research_request")
        try:
            return await _on_connection(request, service, submission)
        except AcademicUnavailable as exc:
            code = str(exc)
            if code == "academic_disabled":
                response = _error(422, "invalid_research_request")
                response.headers["X-ResearchPilot-Reason"] = code
                return response
            return _error(403, code)
        except CapacityReached:
            return _error(429, "research_capacity_reached")
        except Exception:
            return _error(500, "research_execution_error")

    @app.get("/runs/{run_id}")
    async def get_run(run_id: str):
        result = service.results.get(run_id)
        return JSONResponse(result.to_dict()) if result else _error(404, "unknown_run")

    @app.get("/runs/{run_id}/report")
    async def get_report(run_id: str, format: str = "markdown"):
        result = service.results.get(run_id)
        if result is None:
            return _error(404, "unknown_run")
        if format not in ("markdown", "json"):
            return _error(422, "invalid_report_format")
        variants: dict[str, tuple[str, str]] = {
            "markdown": ("md", "text/markdown"),
            "json": ("json", "application/json"),
        }
        extension, media_type = variants[format]
        content = markdown(result) if format == "markdown" else result.run.report.to_json().encode("utf-8")
        return Response(content, media_type=media_type, headers={
            "Content-Disposition": f'attachment; filename="researchpilot-{result.run_id}.{extension}"',
        })

    return app
