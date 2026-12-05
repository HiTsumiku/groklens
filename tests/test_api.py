from __future__ import annotations

import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from groklens.config import Settings
from groklens.db import Database
from groklens.fetcher import XThreadFetcher
from groklens.web import create_app

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _make_test_app(
    *,
    rate_limit: int = 20,
    daily_cap: int = 200,
    api_key: str = "",
    mock_transport: httpx.BaseTransport | None = None,
):
    settings = Settings(
        llm_base_url="https://api.x.ai/v1",
        llm_api_key=api_key,
        llm_model="grok-4.7",
        db_path=":memory:",
        analyze_rate_limit_per_hour=rate_limit,
        llm_daily_cap=daily_cap,
        fetch_timeout_seconds=15.0,
        host="127.0.0.1",
        port=8000,
        log_level="info",
    )
    db = Database(":memory:")
    client = httpx.AsyncClient(transport=mock_transport) if mock_transport else None
    fetcher = XThreadFetcher(db=db, client=client)
    return create_app(settings=settings, db=db, fetcher=fetcher)


def test_api_health_and_pages() -> None:
    app = _make_test_app()
    with TestClient(app) as tc:
        r = tc.get("/healthz")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["llm_enabled"] is False

        home = tc.get("/")
        assert home.status_code == 200
        assert "Offline demo mode" in home.text

        hist = tc.get("/history")
        assert hist.status_code == 200


def test_api_analyze_pasted_and_permalink_flow() -> None:
    app = _make_test_app()
    with TestClient(app) as tc:
        resp = tc.post(
            "/api/analyze",
            json={
                "pasted_text": "Open-source GrokLens turns X threads into structured reports! #Grok\n\nSecond post in the thread with 50% faster triage.",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        report_id = data["id"]
        assert data["analysis_mode"] == "offline"
        assert data["permalink"] == f"/r/{report_id}"
        assert data["stats"]["post_count"] == 2

        # Permalink HTML
        page = tc.get(f"/r/{report_id}")
        assert page.status_code == 200
        assert report_id in page.text
        assert "Offline demo mode" in page.text

        # Reports list & single JSON & Markdown
        listed = tc.get("/api/reports").json()
        assert listed["total"] == 1
        assert listed["reports"][0]["id"] == report_id

        fetched_json = tc.get(f"/api/reports/{report_id}")
        assert fetched_json.status_code == 200
        assert fetched_json.json()["id"] == report_id

        md = tc.get(f"/api/reports/{report_id}/markdown")
        assert md.status_code == 200
        assert "# GrokLens Report" in md.text


def test_api_fetch_mocked_and_error_handling() -> None:
    gql_payload = json.loads((FIXTURES_DIR / "graphql_tweet_detail.json").read_text(encoding="utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        if "guest/activate.json" in request.url.path:
            return httpx.Response(200, json={"guest_token": "tok-1"})
        if "TweetDetail" in request.url.path:
            return httpx.Response(200, json=gql_payload)
        return httpx.Response(404)

    app = _make_test_app(mock_transport=httpx.MockTransport(handler))
    with TestClient(app) as tc:
        bad = tc.post("/api/fetch", json={"url_or_id": "not-a-valid-url"})
        assert bad.status_code == 400
        assert bad.json()["error"] == "invalid_url"
        assert bad.json()["paste_fallback_recommended"] is True

        ok = tc.post("/api/fetch", json={"url_or_id": "https://x.com/ada_dev/status/101"})
        assert ok.status_code == 200
        assert ok.json()["tweet_id"] == "101"
        assert ok.json()["source"] == "graphql"


def test_api_rate_limit_and_daily_cap() -> None:
    app = _make_test_app(rate_limit=2)
    with TestClient(app) as tc:
        assert tc.post("/api/analyze", json={"pasted_text": "One"}).status_code == 200
        assert tc.post("/api/analyze", json={"pasted_text": "Two"}).status_code == 200
        third = tc.post("/api/analyze", json={"pasted_text": "Three"})
        assert third.status_code == 429
        assert third.json()["error"] == "rate_limited"

    cap_app = _make_test_app(rate_limit=20, daily_cap=0, api_key="xai-key")
    with TestClient(cap_app) as tc:
        capped = tc.post("/api/analyze", json={"pasted_text": "Test LLM cap"})
        assert capped.status_code == 429
        assert capped.json()["error"] == "daily_cap_reached"


def test_failed_fetch_does_not_consume_llm_daily_cap() -> None:
    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    app = _make_test_app(
        rate_limit=20,
        daily_cap=1,
        api_key="xai-key",
        mock_transport=httpx.MockTransport(fail_handler),
    )
    with TestClient(app) as tc:
        bad = tc.post("/api/analyze", json={"url_or_id": "not-a-url"})
        assert bad.status_code == 400
        missing = tc.post("/api/analyze", json={"url_or_id": "https://x.com/jack/status/1234567890123456789"})
        assert missing.status_code == 404

        # The 1 daily LLM slot must still be unconsumed; force_offline=True skips it,
        # while a regular pasted_text call consumes the single slot and the next hits 429.
        assert tc.app.state.db.get_bucket_count(
            f"llm_daily:{__import__('datetime').datetime.now(__import__('datetime').timezone.utc).strftime('%Y%m%d')}"
        ) == 0
