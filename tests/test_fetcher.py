from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from groklens.db import Database
from groklens.fetcher import (
    XThreadFetcher,
    compute_syndication_token,
    parse_graphql_tweet_detail,
    parse_syndication_tweet,
    parse_tweet_id,
)
from groklens.models import FetchError, FetchErrorCode

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_parse_tweet_id_variants() -> None:
    assert parse_tweet_id("20") == "20"
    assert parse_tweet_id("https://x.com/jack/status/20") == "20"
    assert parse_tweet_id("https://twitter.com/jack/status/20?s=20") == "20"
    assert parse_tweet_id("https://mobile.twitter.com/user_1/status/1874500123456789012/photo/1") == "1874500123456789012"
    assert parse_tweet_id("https://x.com/i/web/status/9988776655") == "9988776655"

    with pytest.raises(FetchError) as exc_info:
        parse_tweet_id("https://example.com/not-a-tweet")
    assert exc_info.value.code == FetchErrorCode.INVALID_URL


def test_compute_syndication_token() -> None:
    tok_small = compute_syndication_token("20")
    assert tok_small
    assert "0" not in tok_small
    assert "." not in tok_small

    tok_large = compute_syndication_token("1800000000000000000")
    assert tok_large
    assert "0" not in tok_large
    assert "." not in tok_large


def test_parse_graphql_tweet_detail_fixture() -> None:
    payload = json.loads((FIXTURES_DIR / "graphql_tweet_detail.json").read_text(encoding="utf-8"))
    ctx = parse_graphql_tweet_detail(payload, "101")

    assert ctx.source == "graphql"
    assert ctx.tweet_id == "101"
    assert ctx.focal_tweet.author.screen_name == "ada_dev"
    assert ctx.focal_tweet.metrics.likes == 850
    assert ctx.focal_tweet.metrics.views == 98500
    assert ctx.focal_tweet.entities.hashtags == ["Grok", "AI"]
    assert ctx.focal_tweet.entities.mentions == ["xai"]
    assert ctx.focal_tweet.entities.urls == ["https://example.com/bench"]

    assert [t.id for t in ctx.parent_chain] == ["100"]
    # Tweet 103 is by bob_other so it must be excluded from author's self-thread
    assert [t.id for t in ctx.self_thread] == ["102", "104"]
    assert ctx.quoted_tweet is not None
    assert ctx.quoted_tweet.id == "99"
    assert ctx.quoted_tweet.author.screen_name == "xai"


def test_parse_syndication_tweet_fixture() -> None:
    payload = json.loads((FIXTURES_DIR / "syndication_tweet.json").read_text(encoding="utf-8"))
    ctx = parse_syndication_tweet(payload, "200")

    assert ctx.source == "syndication"
    assert ctx.tweet_id == "200"
    assert ctx.focal_tweet.author.screen_name == "grace_h"
    assert ctx.focal_tweet.media[0].type == "photo"
    assert [t.id for t in ctx.parent_chain] == ["199"]
    assert ctx.quoted_tweet is not None
    assert ctx.quoted_tweet.id == "198"


def test_fetcher_primary_cache_and_fallback() -> None:
    gql_payload = json.loads((FIXTURES_DIR / "graphql_tweet_detail.json").read_text(encoding="utf-8"))
    synd_payload = json.loads((FIXTURES_DIR / "syndication_tweet.json").read_text(encoding="utf-8"))

    async def _run() -> None:
        db = Database(":memory:")
        calls: list[str] = []

        def primary_handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.host + request.url.path)
            if "guest/activate.json" in request.url.path:
                return httpx.Response(200, json={"guest_token": "guest-123"})
            if "TweetDetail" in request.url.path:
                return httpx.Response(200, json=gql_payload)
            return httpx.Response(404)

        async with httpx.AsyncClient(transport=httpx.MockTransport(primary_handler)) as client:
            fetcher = XThreadFetcher(db=db, client=client)
            first = await fetcher.fetch("https://x.com/ada_dev/status/101")
            assert first.cached is False
            assert first.source == "graphql"
            assert len(calls) == 2

            # Second fetch must hit SQLite cache without HTTP calls
            second = await fetcher.fetch("https://x.com/ada_dev/status/101")
            assert second.cached is True
            assert second.focal_tweet.id == "101"
            assert len(calls) == 2

        # Now test fallback when GraphQL guest activation is blocked (403)
        def fallback_handler(request: httpx.Request) -> httpx.Response:
            if "guest/activate.json" in request.url.path:
                return httpx.Response(403, text="Forbidden")
            if "cdn.syndication.twimg.com" in request.url.host:
                return httpx.Response(200, json=synd_payload)
            return httpx.Response(404)

        async with httpx.AsyncClient(transport=httpx.MockTransport(fallback_handler)) as client:
            fetcher = XThreadFetcher(db=db, client=client)
            fb = await fetcher.fetch("https://x.com/grace_h/status/200")
            assert fb.source == "syndication"
            assert fb.tweet_id == "200"

        # Now test both failing -> clean typed FetchError
        def fail_all_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, text="Blocked")

        async with httpx.AsyncClient(transport=httpx.MockTransport(fail_all_handler)) as client:
            fetcher = XThreadFetcher(db=db, client=client)
            with pytest.raises(FetchError) as exc_info:
                await fetcher.fetch("https://x.com/someone/status/99999")
            assert exc_info.value.code == FetchErrorCode.UPSTREAM_BLOCKED
            assert exc_info.value.to_dict()["paste_fallback_recommended"] is True

    asyncio.run(_run())
