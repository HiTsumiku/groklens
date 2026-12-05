from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from groklens.analyzer import (
    OFFLINE_MODE_NOTICE,
    analyze_offline,
    analyze_with_llm,
    build_thread_from_pasted_text,
)
from groklens.config import Settings
from groklens.fetcher import parse_graphql_tweet_detail

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _dummy_settings(api_key: str = "") -> Settings:
    return Settings(
        llm_base_url="https://api.x.ai/v1",
        llm_api_key=api_key,
        llm_model="grok-4.7",
        db_path=":memory:",
        analyze_rate_limit_per_hour=20,
        llm_daily_cap=200,
        fetch_timeout_seconds=15.0,
        host="127.0.0.1",
        port=8000,
        log_level="info",
    )


def test_offline_analyzer_on_thread_fixture() -> None:
    payload = json.loads((FIXTURES_DIR / "graphql_tweet_detail.json").read_text(encoding="utf-8"))
    thread = parse_graphql_tweet_detail(payload, "101")

    report = analyze_offline(thread)
    assert report.analysis_mode == "offline"
    assert report.mode_notice == OFFLINE_MODE_NOTICE
    assert report.tldr
    assert len(report.key_points) >= 2
    assert len(report.notable_claims) >= 1
    assert report.stats.post_count == 4  # parent 100 + focal 101 + self-thread 102, 104
    assert report.stats.has_quoted is True
    assert report.stats.total_likes == 120 + 850 + 310 + 190
    assert "Grok" in report.stats.hashtags
    assert "xai" in report.stats.mentions
    assert "https://example.com/bench" in report.stats.links
    assert len(report.follow_up_questions) >= 2


def test_offline_analyzer_en_zh_sentiment_and_pasted_thread() -> None:
    zh_thread = build_thread_from_pasted_text(
        "太好了！xAI 的 Grok 4.7 实现了重大突破和创新，开发体验非常强大。\n\n"
        "期待更多开源工具支持 #Grok #AI https://x.ai"
    )
    report_zh = analyze_offline(zh_thread, input_mode="text")
    assert report_zh.sentiment.label == "positive"
    assert report_zh.sentiment.score > 0
    assert report_zh.stats.post_count == 2
    assert "zh" in report_zh.stats.languages

    neg_thread = build_thread_from_pasted_text(
        "Terrible outage today. The API is broken, slow, and causing serious failure and risk."
    )
    report_neg = analyze_offline(neg_thread, input_mode="text")
    assert report_neg.sentiment.label == "negative"
    assert report_neg.sentiment.score < 0

    negated_pos = build_thread_from_pasted_text(
        "This update is not good and not helpful at all."
    )
    report_negated = analyze_offline(negated_pos, input_mode="text")
    assert report_negated.sentiment.score < 0


def test_llm_analyzer_with_json_repair() -> None:
    thread = build_thread_from_pasted_text("xAI launched Grok 4.7 for builders.")
    settings = _dummy_settings(api_key="xai-test-key")
    attempt = {"count": 0}

    valid_json = {
        "tldr": "xAI launched Grok 4.7 tailored for builders.",
        "key_points": ["Grok 4.7 targets developer workflows."],
        "notable_claims": [
            {"claim": "xAI launched Grok 4.7", "stance": "factual", "evidence_hint": "Stated in post"}
        ],
        "sentiment": {"label": "positive", "score": 0.65, "rationale": "Upbeat product launch"},
        "entities": {"people": [], "orgs": ["xAI"], "topics": ["Grok 4.7"]},
        "why_it_matters": "Expands builder tooling around Grok APIs.",
        "follow_up_questions": ["What pricing tiers apply to Grok 4.7?"],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        attempt["count"] += 1
        if attempt["count"] == 1:
            # First call returns malformed JSON to exercise 1x repair path
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "{not valid json"}}]},
            )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(valid_json)}}]},
        )

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            report = await analyze_with_llm(thread, settings, input_mode="text", client=client)
            assert attempt["count"] == 2
            assert report.analysis_mode == "grok"
            assert report.model == "grok-4.7"
            assert report.tldr == valid_json["tldr"]
            assert report.entities.orgs == ["xAI"]

    asyncio.run(_run())


def test_offline_analyzer_cjk_and_newline_entities() -> None:
    zh_solved = build_thread_from_pasted_text("现在有一个 AI 应用，解决了这个问题，非常推荐。")
    rep = analyze_offline(zh_solved, input_mode="text")
    assert rep.sentiment.label == "positive"
    assert rep.sentiment.score > 0

    multiline = build_thread_from_pasted_text(
        "Agency > Intelligence.\n\nAre you hiring for agency? Intelligence is abundant."
    )
    rep_ml = analyze_offline(multiline, input_mode="text")
    assert all("\n" not in p for p in rep_ml.entities.people)

    ja_post = build_thread_from_pasted_text("新機能リリース！ #月に行くならお年玉")
    rep_ja = analyze_offline(ja_post, input_mode="text")
    assert "#月に行くならお年玉" in rep_ja.entities.topics
    assert "#月" not in rep_ja.entities.topics
