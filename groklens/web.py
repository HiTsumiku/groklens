"""FastAPI web application and REST API for GrokLens."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from groklens import __version__
from groklens.analyzer import (
    OFFLINE_MODE_NOTICE,
    AnalysisError,
    analyze_thread,
    build_thread_from_pasted_text,
)
from groklens.config import Settings, get_settings
from groklens.db import Database
from groklens.fetcher import XThreadFetcher
from groklens.formatters import report_to_markdown
from groklens.models import AnalyzeRequest, FetchError, FetchRequest
from groklens.rate_limit import (
    RateLimitExceeded,
    check_and_consume_ip_limit,
    check_and_consume_llm_daily_cap,
)

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "127.0.0.1"


def create_app(
    *,
    settings: Optional[Settings] = None,
    db: Optional[Database] = None,
    fetcher: Optional[XThreadFetcher] = None,
) -> FastAPI:
    """Create and configure the GrokLens FastAPI application."""
    cfg = settings or get_settings()
    database = db or Database(cfg.db_path)
    thread_fetcher = fetcher or XThreadFetcher(
        db=database,
        timeout_seconds=cfg.fetch_timeout_seconds,
    )

    app = FastAPI(
        title="GrokLens",
        version=__version__,
        description="Fetch X posts and summarize them with Grok or a local offline fallback.",
    )
    app.state.settings = cfg
    app.state.db = database
    app.state.fetcher = thread_fetcher

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        return FileResponse(str(STATIC_DIR / "favicon.svg"), media_type="image/svg+xml")

    # ---- Health & REST API ----

    @app.get("/healthz")
    async def healthz() -> dict[str, object]:
        return {
            "status": "ok",
            "version": __version__,
            "llm_enabled": cfg.llm_enabled,
            "model": cfg.llm_model if cfg.llm_enabled else "offline-extractive-v1",
            "reports_count": database.count_reports(),
        }

    @app.post("/api/fetch")
    async def api_fetch(payload: FetchRequest) -> JSONResponse:
        try:
            thread = await thread_fetcher.fetch(
                payload.url_or_id,
                use_cache=payload.use_cache,
            )
            return JSONResponse(status_code=200, content=thread.model_dump())
        except FetchError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    @app.post("/api/analyze")
    async def api_analyze(request: Request, payload: AnalyzeRequest) -> JSONResponse:
        has_url = bool(payload.url_or_id and payload.url_or_id.strip())
        has_text = bool(payload.pasted_text and payload.pasted_text.strip())

        if not has_url and not has_text:
            return JSONResponse(
                status_code=400,
                content={
                    "error": "invalid_input",
                    "message": "Provide either url_or_id or pasted_text.",
                },
            )

        ip = _client_ip(request)
        try:
            check_and_consume_ip_limit(database, ip, cfg.analyze_rate_limit_per_hour)
        except RateLimitExceeded as exc:
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(exc.retry_after_seconds)},
                content={"error": "rate_limited", "message": exc.message},
            )

        try:
            if has_url:
                thread = await thread_fetcher.fetch(
                    payload.url_or_id or "",
                    use_cache=payload.use_cache,
                )
                input_mode = "url"
            else:
                thread = build_thread_from_pasted_text(payload.pasted_text or "")
                input_mode = "text"

            use_llm = cfg.llm_enabled and not payload.force_offline
            if use_llm:
                try:
                    check_and_consume_llm_daily_cap(database, cfg.llm_daily_cap)
                except RateLimitExceeded as exc:
                    return JSONResponse(
                        status_code=429,
                        headers={"Retry-After": str(exc.retry_after_seconds)},
                        content={"error": "daily_cap_reached", "message": exc.message},
                    )

            report = await analyze_thread(
                thread,
                cfg,
                input_mode=input_mode,
                force_offline=payload.force_offline,
            )
            database.save_report(report)
            body = report.model_dump()
            body["permalink"] = f"/r/{report.id}"
            return JSONResponse(status_code=200, content=body)
        except FetchError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_dict())
        except AnalysisError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"error": "analysis_failed", "message": exc.message},
            )

    @app.get("/api/reports")
    async def api_list_reports(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, object]:
        items = database.list_reports(limit=limit, offset=offset)
        return {
            "total": database.count_reports(),
            "limit": limit,
            "offset": offset,
            "reports": [item.model_dump() for item in items],
        }

    @app.get("/api/reports/{report_id}")
    async def api_get_report(report_id: str) -> JSONResponse:
        report = database.get_report(report_id)
        if not report:
            raise HTTPException(status_code=404, detail="Report not found")
        body = report.model_dump()
        body["permalink"] = f"/r/{report.id}"
        return JSONResponse(status_code=200, content=body)

    @app.get("/api/reports/{report_id}/markdown", response_class=PlainTextResponse)
    async def api_get_report_markdown(report_id: str) -> PlainTextResponse:
        report = database.get_report(report_id)
        if not report:
            raise HTTPException(status_code=404, detail="Report not found")
        return PlainTextResponse(report_to_markdown(report), media_type="text/markdown; charset=utf-8")

    # ---- Server-rendered HTML Pages ----

    @app.get("/", response_class=HTMLResponse)
    async def home_page(request: Request) -> HTMLResponse:
        recent = database.list_reports(limit=8, offset=0)
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "llm_enabled": cfg.llm_enabled,
                "llm_model": cfg.llm_model,
                "offline_notice": OFFLINE_MODE_NOTICE,
                "recent_reports": recent,
                "active_nav": "home",
            },
        )

    @app.get("/r/{report_id}", response_class=HTMLResponse)
    async def report_page(request: Request, report_id: str) -> HTMLResponse:
        report = database.get_report(report_id)
        if not report:
            raise HTTPException(status_code=404, detail="Report not found")
        return templates.TemplateResponse(
            request,
            "report.html",
            {
                "report": report,
                "report_markdown": report_to_markdown(report),
                "llm_enabled": cfg.llm_enabled,
                "active_nav": "report",
            },
        )

    @app.get("/history", response_class=HTMLResponse)
    async def history_page(
        request: Request,
        page: int = Query(default=1, ge=1),
    ) -> HTMLResponse:
        per_page = 20
        offset = (page - 1) * per_page
        reports = database.list_reports(limit=per_page, offset=offset)
        total = database.count_reports()
        has_next = offset + len(reports) < total
        return templates.TemplateResponse(
            request,
            "history.html",
            {
                "reports": reports,
                "total": total,
                "page": page,
                "has_prev": page > 1,
                "has_next": has_next,
                "llm_enabled": cfg.llm_enabled,
                "active_nav": "history",
            },
        )

    return app


app = create_app()
