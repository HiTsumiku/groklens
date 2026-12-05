"""Provider-abstracted analysis engine (xAI Grok / OpenAI-compatible + Offline analyzer)."""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Literal, Optional

import httpx
from pydantic import BaseModel, Field, ValidationError

from groklens.config import Settings
from groklens.models import (
    IntelligenceReport,
    NotableClaim,
    ReportEntities,
    SentimentResult,
    ThreadContext,
    ThreadStats,
    TweetAuthor,
    TweetEntities,
    TweetItem,
)

OFFLINE_MODE_NOTICE = "Offline demo mode — add a Grok API key for full AI analysis"

_HASHTAG_RE = re.compile(r"#([A-Za-z0-9_\u4e00-\u9fff]+)")
_MENTION_RE = re.compile(r"@([A-Za-z0-9_]{1,30})")
_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+|\n+")
_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_'-]{1,}|[\u4e00-\u9fff]{2,}")
_CAPITALIZED_PHRASE_RE = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b")
_ACRONYM_RE = re.compile(r"\b([A-Z]{2,6})\b")

_EN_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were", "have",
    "has", "had", "not", "but", "you", "your", "they", "their", "them", "about", "what",
    "when", "where", "which", "who", "will", "would", "could", "should", "can", "just",
    "more", "most", "some", "into", "over", "than", "then", "also", "been", "being",
    "there", "here", "only", "very", "much", "make", "made", "like", "know", "think",
    "going", "really", "still", "because", "through", "after", "before", "while", "http",
    "https", "com", "www", "tco",
}

_KNOWN_ORGS = {
    "xai", "grok", "openai", "anthropic", "google", "deepmind", "meta", "microsoft",
    "apple", "nvidia", "tesla", "spacex", "twitter", "x", "github", "amazon", "aws",
    "cloudflare", "vercel", "huggingface", "mistral", "perplexity", "sec", "fda",
}

_EN_POS = {
    "good", "great", "awesome", "amazing", "excellent", "love", "loved", "best", "win",
    "winning", "breakthrough", "impressive", "fast", "clean", "helpful", "smart",
    "bullish", "growth", "success", "successful", "excited", "exciting", "happy",
    "brilliant", "solid", "strong", "positive", "innovative", "launch", "launched",
    "ship", "shipped", "improve", "improved", "progress", "opportunity", "clear",
    "accurate", "transparent", "open", "reliable", "thank", "thanks", "congrats",
}

_EN_NEG = {
    "bad", "terrible", "awful", "worst", "hate", "hated", "fail", "failed", "failure",
    "broken", "slow", "bug", "bugs", "scam", "fraud", "fake", "bearish", "crash",
    "crashed", "drop", "dropped", "risk", "risks", "danger", "dangerous", "concern",
    "concerning", "worried", "wrong", "error", "issue", "issues", "problem", "problems",
    "lie", "lies", "misleading", "toxic", "banned", "blocked", "outage", "loss", "lost",
    "disappointing", "weak", "mess", "garbage", "spam",
}

_EN_NEGATIONS = {"not", "no", "never", "dont", "don't", "isnt", "isn't", "cant", "can't", "wont", "won't"}

_ZH_POS = [
    "太好了", "很棒", "优秀", "厉害", "支持", "突破", "利好", "增长", "成功", "创新",
    "喜欢", "推荐", "给力", "强大", "清晰", "值得", "惊喜", "提升", "开源", "高效",
    "稳定", "牛", "赞", "好", "棒", "强",
]

_ZH_NEG = [
    "糟糕", "太差", "失败", "暴跌", "骗局", "垃圾", "风险", "问题", "崩盘", "失望",
    "反对", "误导", "漏洞", "卡顿", "封号", "封锁", "造假", "虚假", "危险", "担忧",
    "糟糕", "差", "烂", "坑", "崩", "跌", "慢", "贵",
]


class AnalysisError(Exception):
    """Raised when LLM analysis fails after retry/repair."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class _LLMReportPayload(BaseModel):
    tldr: str = Field(..., min_length=1)
    key_points: list[str] = Field(default_factory=list)
    notable_claims: list[NotableClaim] = Field(default_factory=list)
    sentiment: SentimentResult = Field(default_factory=SentimentResult)
    entities: ReportEntities = Field(default_factory=ReportEntities)
    why_it_matters: str = ""
    follow_up_questions: list[str] = Field(default_factory=list)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _new_report_id(seed: str) -> str:
    digest = hashlib.sha1(f"{seed}:{uuid.uuid4().hex}".encode("utf-8")).hexdigest()
    return digest[:10]


def _clean_text_for_nlp(text: str) -> str:
    return _URL_RE.sub("", text).strip()


def build_thread_from_pasted_text(pasted_text: str, source_url: str = "") -> ThreadContext:
    """Convert raw pasted post/thread text into a ThreadContext."""
    cleaned = (pasted_text or "").strip()
    if not cleaned:
        raise AnalysisError("Pasted text cannot be empty.", status_code=400)

    blocks = [b.strip() for b in re.split(r"\n{2,}", cleaned) if b.strip()]
    if not blocks:
        blocks = [cleaned]

    def _make_item(idx: int, body: str, prev_id: Optional[str]) -> TweetItem:
        hashtags = list(dict.fromkeys(_HASHTAG_RE.findall(body)))
        mentions = list(dict.fromkeys(_MENTION_RE.findall(body)))
        urls = list(dict.fromkeys(_URL_RE.findall(body)))
        lang = "zh" if _CJK_RE.search(body) else "en"
        return TweetItem(
            id=f"pasted-{idx}",
            text=body,
            lang=lang,
            author=TweetAuthor(id="pasted", name="Pasted Post", screen_name="pasted"),
            entities=TweetEntities(hashtags=hashtags, mentions=mentions, urls=urls),
            in_reply_to_status_id=prev_id,
            conversation_id="pasted-0",
        )

    focal = _make_item(0, blocks[0], None)
    self_thread: list[TweetItem] = []
    prev_id = focal.id
    for idx, block in enumerate(blocks[1:], start=1):
        item = _make_item(idx, block, prev_id)
        self_thread.append(item)
        prev_id = item.id

    return ThreadContext(
        source="pasted",
        tweet_id="pasted",
        url=source_url or "pasted://text",
        focal_tweet=focal,
        parent_chain=[],
        self_thread=self_thread,
        quoted_tweet=None,
        fetched_at=_utc_now_iso(),
        cached=False,
    )


def compute_thread_stats(thread: ThreadContext) -> ThreadStats:
    """Compute engagement, structural, and entity statistics over a ThreadContext."""
    tweets = thread.all_tweets()
    if thread.quoted_tweet and all(t.id != thread.quoted_tweet.id for t in tweets):
        stat_tweets = [*tweets]
    else:
        stat_tweets = tweets

    hashtags: list[str] = []
    mentions: list[str] = []
    links: list[str] = []
    languages: list[str] = []

    total_likes = 0
    total_retweets = 0
    total_replies = 0
    total_views = 0
    word_count = 0
    char_count = 0

    for t in stat_tweets:
        total_likes += t.metrics.likes
        total_retweets += t.metrics.retweets
        total_replies += t.metrics.replies
        total_views += t.metrics.views

        cleaned = _clean_text_for_nlp(t.text)
        char_count += len(t.text)
        # Count words (Latin tokens + CJK chars)
        latin_words = re.findall(r"[A-Za-z0-9_'-]+", cleaned)
        cjk_chars = _CJK_RE.findall(cleaned)
        word_count += len(latin_words) + len(cjk_chars)

        hashtags.extend(t.entities.hashtags)
        hashtags.extend(_HASHTAG_RE.findall(t.text))
        mentions.extend(t.entities.mentions)
        mentions.extend(_MENTION_RE.findall(t.text))
        links.extend(t.entities.urls)
        links.extend(_URL_RE.findall(t.text))

        if t.lang and t.lang != "und":
            languages.append(t.lang)
        elif _CJK_RE.search(t.text):
            languages.append("zh")
        else:
            languages.append("en")

    return ThreadStats(
        post_count=len(stat_tweets),
        parent_count=len(thread.parent_chain),
        self_thread_count=len(thread.self_thread),
        has_quoted=thread.quoted_tweet is not None,
        total_likes=total_likes,
        total_retweets=total_retweets,
        total_replies=total_replies,
        total_views=total_views,
        word_count=word_count,
        char_count=char_count,
        hashtags=list(dict.fromkeys(h.lstrip("#") for h in hashtags if h)),
        mentions=list(dict.fromkeys(m.lstrip("@") for m in mentions if m)),
        links=list(dict.fromkeys(links)),
        languages=list(dict.fromkeys(languages)),
    )


def _score_sentiment_en_zh(text: str) -> SentimentResult:
    lower = text.lower()
    tokens = re.findall(r"[a-z']+", lower)

    pos_hits: list[str] = []
    neg_hits: list[str] = []

    for idx, tok in enumerate(tokens):
        negated = idx > 0 and tokens[idx - 1] in _EN_NEGATIONS
        if tok in _EN_POS:
            if negated:
                neg_hits.append(f"not {tok}")
            else:
                pos_hits.append(tok)
        elif tok in _EN_NEG:
            if negated:
                pos_hits.append(f"not {tok}")
            else:
                neg_hits.append(tok)

    for phrase in _ZH_POS:
        if phrase in text:
            pos_hits.append(phrase)
    for phrase in _ZH_NEG:
        if phrase in text:
            neg_hits.append(phrase)

    pos_n = len(pos_hits)
    neg_n = len(neg_hits)
    total = pos_n + neg_n

    if total == 0:
        return SentimentResult(
            label="neutral",
            score=0.0,
            rationale="No strong positive or negative lexicon markers detected; tone appears informational or neutral.",
        )

    raw_score = (pos_n - neg_n) / max(total, 3)
    score = round(max(-1.0, min(1.0, raw_score)), 2)

    if pos_n > 0 and neg_n > 0 and abs(pos_n - neg_n) <= max(1, total // 3):
        label: Literal["positive", "negative", "neutral", "mixed"] = "mixed"
    elif score >= 0.15:
        label = "positive"
    elif score <= -0.15:
        label = "negative"
    else:
        label = "neutral"

    pos_preview = ", ".join(dict.fromkeys(pos_hits[:3]))
    neg_preview = ", ".join(dict.fromkeys(neg_hits[:3]))
    parts = [f"Matched {pos_n} positive and {neg_n} negative EN/ZH lexicon signals"]
    if pos_preview:
        parts.append(f"positive: {pos_preview}")
    if neg_preview:
        parts.append(f"negative: {neg_preview}")
    return SentimentResult(label=label, score=score, rationale="; ".join(parts) + ".")


def _extract_sentences_weighted(thread: ThreadContext) -> list[tuple[float, str]]:
    """Extract candidate sentences scored by position, engagement, and term frequency."""
    tweets = thread.all_tweets()
    full_corpus = " ".join(_clean_text_for_nlp(t.text) for t in tweets)
    term_counts = Counter(
        w.lower()
        for w in _WORD_RE.findall(full_corpus)
        if w.lower() not in _EN_STOPWORDS and len(w) >= 2
    )

    candidates: list[tuple[float, str]] = []
    seen_norm: set[str] = set()

    for t_idx, tweet in enumerate(tweets):
        cleaned = _clean_text_for_nlp(tweet.text)
        if not cleaned:
            continue

        is_focal = tweet.id == thread.focal_tweet.id
        pos_weight = 1.6 if is_focal else max(0.75, 1.3 - 0.1 * t_idx)
        engagement = tweet.metrics.likes + 2 * tweet.metrics.retweets + tweet.metrics.replies
        eng_weight = 1.0 + 0.18 * math.log1p(max(0, engagement))

        raw_sents = [s.strip() for s in _SENTENCE_SPLIT_RE.split(cleaned) if s.strip()]
        if not raw_sents:
            raw_sents = [cleaned]

        for s_idx, sent in enumerate(raw_sents):
            norm = re.sub(r"\s+", " ", sent.lower())
            if norm in seen_norm or len(sent) < 6:
                continue
            seen_norm.add(norm)

            words = [w.lower() for w in _WORD_RE.findall(sent) if w.lower() not in _EN_STOPWORDS]
            tf_score = sum(min(term_counts[w], 4) for w in words) / max(len(words), 1)
            lead_bonus = 1.25 if s_idx == 0 else 1.0
            digit_bonus = 1.15 if re.search(r"\d", sent) else 1.0
            length_penalty = 0.7 if len(sent) < 20 else (0.85 if len(sent) > 260 else 1.0)

            score = pos_weight * eng_weight * lead_bonus * digit_bonus * length_penalty * (1.0 + 0.35 * tf_score)
            candidates.append((score, sent))

    if thread.quoted_tweet:
        q_text = _clean_text_for_nlp(thread.quoted_tweet.text)
        if q_text:
            candidates.append((1.1, f"Quoted @{thread.quoted_tweet.author.screen_name}: {q_text[:180]}"))

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return candidates


def _extract_claims(sentences: list[tuple[float, str]]) -> list[NotableClaim]:
    claims: list[NotableClaim] = []
    for _, sent in sentences:
        lower = sent.lower()
        stance: Literal["factual", "opinion", "prediction", "speculative", "disputed"] = "opinion"
        hint = "Derived from thread text"

        if re.search(r"\b(will|going to|expect|forecast|predict|by 20\d\d)\b", lower) or any(
            k in sent for k in ("将", "将会", "预测", "预计")
        ):
            stance = "prediction"
            hint = "Forward-looking statement"
        elif re.search(r"\b\d+(?:\.\d+)?%|\$\d+|\b20\d\d\b|\b\d{2,}\b", sent):
            stance = "factual"
            hint = "Contains quantitative/date reference"
        elif any(k in lower for k in ("maybe", "might", "rumor", "allegedly", "could be")) or any(
            k in sent for k in ("可能", "或许", "据说", "传闻")
        ):
            stance = "speculative"
            hint = "Hedging or unverified framing"
        elif len(sent) < 25:
            continue

        claims.append(NotableClaim(claim=sent[:240], stance=stance, evidence_hint=hint))
        if len(claims) >= 4:
            break

    if not claims and sentences:
        claims.append(
            NotableClaim(
                claim=sentences[0][1][:240],
                stance="opinion",
                evidence_hint="Primary statement from post",
            )
        )
    return claims


def _extract_entities_offline(thread: ThreadContext, stats: ThreadStats) -> ReportEntities:
    tweets = [*thread.all_tweets(), *([thread.quoted_tweet] if thread.quoted_tweet else [])]
    full_text = "\n".join(_clean_text_for_nlp(t.text) for t in tweets)

    people: list[str] = []
    if thread.focal_tweet.author.screen_name not in ("unknown", "pasted"):
        people.append(f"@{thread.focal_tweet.author.screen_name}")
    for m in stats.mentions:
        handle = f"@{m}"
        if handle not in people:
            people.append(handle)
    for phrase in _CAPITALIZED_PHRASE_RE.findall(full_text):
        if phrase.lower() not in _KNOWN_ORGS and phrase not in people:
            people.append(phrase)

    orgs: list[str] = []
    tokens_all = re.findall(r"[A-Za-z0-9_]+", full_text)
    for tok in tokens_all:
        if tok.lower() in _KNOWN_ORGS and tok not in orgs:
            orgs.append(tok)
    for acr in _ACRONYM_RE.findall(full_text):
        if acr not in {"AI", "US", "UK", "EU", "URL", "API", "FAQ", "CEO", "CTO"} and acr not in orgs:
            orgs.append(acr)

    topics: list[str] = [f"#{h}" for h in stats.hashtags]
    words = Counter(
        w for w in _WORD_RE.findall(full_text)
        if w.lower() not in _EN_STOPWORDS and len(w) >= 3
    )
    for term, _ in words.most_common(12):
        if len(topics) >= 8:
            break
        if term.lower() not in {o.lower() for o in orgs} and term not in topics:
            topics.append(term)

    return ReportEntities(
        people=people[:8],
        orgs=orgs[:8],
        topics=topics[:8],
    )


def analyze_offline(
    thread: ThreadContext,
    *,
    input_mode: Literal["url", "text"] = "url",
) -> IntelligenceReport:
    """Run deterministic offline analysis (extractive summary + EN/ZH sentiment + stats)."""
    stats = compute_thread_stats(thread)
    scored_sentences = _extract_sentences_weighted(thread)

    if scored_sentences:
        tldr = scored_sentences[0][1]
        if len(tldr) < 60 and len(scored_sentences) > 1:
            tldr = f"{tldr} {scored_sentences[1][1]}"
        tldr = tldr[:320]
    else:
        tldr = thread.focal_tweet.text[:320]

    key_points = [s for _, s in scored_sentences[:5]]
    if not key_points:
        key_points = [thread.focal_tweet.text[:240]]

    combined_text = "\n".join(t.text for t in thread.all_tweets())
    if thread.quoted_tweet:
        combined_text += "\n" + thread.quoted_tweet.text

    sentiment = _score_sentiment_en_zh(combined_text)
    claims = _extract_claims(scored_sentences)
    entities = _extract_entities_offline(thread, stats)

    context_bits: list[str] = [f"{stats.post_count} post(s)"]
    if stats.parent_count:
        context_bits.append(f"{stats.parent_count} parent post(s)")
    if stats.self_thread_count:
        context_bits.append(f"{stats.self_thread_count} self-thread continuation(s)")
    if stats.has_quoted:
        context_bits.append("1 quoted post")

    topic_summary = ", ".join(entities.topics[:3]) if entities.topics else "general commentary"
    eng_summary = (
        f"Observed engagement: {stats.total_likes:,} likes, {stats.total_retweets:,} reposts, "
        f"{stats.total_replies:,} replies."
        if (stats.total_likes or stats.total_retweets or stats.total_replies)
        else "No public engagement metrics were attached (or text was pasted directly)."
    )
    why_it_matters = (
        f"This conversation spans {' + '.join(context_bits)} centered on {topic_summary}. "
        f"{eng_summary} Add a Grok API key for deeper causal context and real-time synthesis."
    )

    main_topic = entities.topics[0] if entities.topics else "this post"
    follow_ups = [
        f"What primary sources or data back up the main claim about {main_topic}?",
        "How have replies or broader X discussions reacted to this thread since publication?",
        "Are there counter-arguments or missing context from earlier in the conversation?",
    ]

    return IntelligenceReport(
        id=_new_report_id(thread.url),
        source_url=thread.url,
        tweet_id=None if thread.tweet_id == "pasted" else thread.tweet_id,
        input_mode=input_mode,
        analysis_mode="offline",
        model="offline-extractive-v1",
        mode_notice=OFFLINE_MODE_NOTICE,
        tldr=tldr,
        key_points=key_points,
        notable_claims=claims,
        sentiment=sentiment,
        entities=entities,
        why_it_matters=why_it_matters,
        follow_up_questions=follow_ups,
        stats=stats,
        thread=thread,
        created_at=_utc_now_iso(),
    )


def _format_thread_for_prompt(thread: ThreadContext) -> str:
    lines: list[str] = [f"Source URL: {thread.url}", f"Retrieval source: {thread.source}"]
    if thread.parent_chain:
        lines.append("\n--- Parent Context ---")
        for t in thread.parent_chain:
            lines.append(f"@{t.author.screen_name} ({t.created_at or 'unknown time'}): {t.text}")

    ft = thread.focal_tweet
    lines.append("\n--- Focal Post ---")
    lines.append(
        f"@{ft.author.screen_name} ({ft.author.name}, likes={ft.metrics.likes}, "
        f"reposts={ft.metrics.retweets}, replies={ft.metrics.replies}): {ft.text}"
    )

    if thread.quoted_tweet:
        qt = thread.quoted_tweet
        lines.append("\n--- Quoted Post ---")
        lines.append(f"@{qt.author.screen_name} ({qt.author.name}): {qt.text}")

    if thread.self_thread:
        lines.append("\n--- Author Self-Thread ---")
        for idx, t in enumerate(thread.self_thread, start=1):
            lines.append(f"[{idx}] @{t.author.screen_name}: {t.text}")

    return "\n".join(lines)


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return text


async def _call_chat_completion(
    client: httpx.AsyncClient,
    settings: Settings,
    messages: list[dict[str, str]],
) -> str:
    endpoint = f"{settings.llm_base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "Content-Type": "application/json",
    }
    body: dict[str, Any] = {
        "model": settings.llm_model,
        "messages": messages,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    try:
        resp = await client.post(endpoint, headers=headers, json=body)
    except httpx.TimeoutException as exc:
        raise AnalysisError("Timed out waiting for LLM API response.", status_code=504) from exc
    except httpx.HTTPError as exc:
        raise AnalysisError(f"Network error calling LLM API: {exc}", status_code=502) from exc

    # Retry once without response_format if an OpenAI-compatible provider rejects it
    if resp.status_code == 400 and "response_format" in resp.text:
        body.pop("response_format", None)
        resp = await client.post(endpoint, headers=headers, json=body)

    if resp.status_code in (401, 403):
        raise AnalysisError("LLM API authentication failed. Check LLM_API_KEY.", status_code=502)
    if resp.status_code == 429:
        raise AnalysisError("LLM API rate limit exceeded.", status_code=429)
    if resp.status_code >= 400:
        raise AnalysisError(
            f"LLM API returned HTTP {resp.status_code}: {resp.text[:240]}",
            status_code=502,
        )

    try:
        data = resp.json()
        return str(data["choices"][0]["message"]["content"])
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise AnalysisError(f"Unexpected LLM API response shape: {exc}", status_code=502) from exc


async def analyze_with_llm(
    thread: ThreadContext,
    settings: Settings,
    *,
    input_mode: Literal["url", "text"] = "url",
    client: Optional[httpx.AsyncClient] = None,
) -> IntelligenceReport:
    """Analyze a thread using the configured OpenAI-compatible LLM (Grok) with 1x JSON repair."""
    schema_hint = {
        "tldr": "Concise 1-2 sentence executive summary in the same language as the post.",
        "key_points": ["3 to 5 crisp bullet takeaways"],
        "notable_claims": [
            {
                "claim": "Specific claim made in the thread",
                "stance": "factual | opinion | prediction | speculative | disputed",
                "evidence_hint": "Brief context on support or framing",
            }
        ],
        "sentiment": {
            "label": "positive | negative | neutral | mixed",
            "score": 0.0,
            "rationale": "Brief explanation of tone",
        },
        "entities": {
            "people": ["Names or @handles"],
            "orgs": ["Companies, institutions, or projects"],
            "topics": ["Key themes or hashtags"],
        },
        "why_it_matters": "2-3 sentences on broader implications or relevance.",
        "follow_up_questions": ["2 to 4 sharp follow-up questions to investigate next"],
    }

    system_prompt = (
        "You are GrokLens, an analytical intelligence assistant for X (Twitter) posts and threads. "
        "Return ONLY valid JSON (no markdown fences, no commentary) matching this exact schema:\n"
        + json.dumps(schema_hint, indent=2)
    )
    user_prompt = "Analyze this X conversation and produce the structured intelligence JSON:\n\n" + _format_thread_for_prompt(thread)

    messages: list[dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    async def _run(http_client: httpx.AsyncClient) -> _LLMReportPayload:
        raw_content = await _call_chat_completion(http_client, settings, messages)
        try:
            cleaned = _strip_json_fences(raw_content)
            return _LLMReportPayload.model_validate_json(cleaned)
        except (ValidationError, ValueError) as first_err:
            # Repair once on parse/validation failure
            repair_messages = [
                *messages,
                {"role": "assistant", "content": raw_content},
                {
                    "role": "user",
                    "content": (
                        f"Your previous output failed JSON schema validation ({first_err}). "
                        "Return ONLY valid, corrected JSON matching the schema."
                    ),
                },
            ]
            repaired_content = await _call_chat_completion(http_client, settings, repair_messages)
            try:
                cleaned_repair = _strip_json_fences(repaired_content)
                return _LLMReportPayload.model_validate_json(cleaned_repair)
            except (ValidationError, ValueError) as second_err:
                raise AnalysisError(
                    f"LLM output failed JSON validation after repair attempt: {second_err}",
                    status_code=502,
                ) from second_err

    if client is not None:
        parsed = await _run(client)
    else:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as http_client:
            parsed = await _run(http_client)

    stats = compute_thread_stats(thread)
    return IntelligenceReport(
        id=_new_report_id(thread.url),
        source_url=thread.url,
        tweet_id=None if thread.tweet_id == "pasted" else thread.tweet_id,
        input_mode=input_mode,
        analysis_mode="grok",
        model=settings.llm_model,
        mode_notice=f"Analyzed with Grok ({settings.llm_model})",
        tldr=parsed.tldr,
        key_points=parsed.key_points,
        notable_claims=parsed.notable_claims,
        sentiment=parsed.sentiment,
        entities=parsed.entities,
        why_it_matters=parsed.why_it_matters,
        follow_up_questions=parsed.follow_up_questions,
        stats=stats,
        thread=thread,
        created_at=_utc_now_iso(),
    )


async def analyze_thread(
    thread: ThreadContext,
    settings: Settings,
    *,
    input_mode: Literal["url", "text"] = "url",
    force_offline: bool = False,
    client: Optional[httpx.AsyncClient] = None,
) -> IntelligenceReport:
    """Analyze a thread using Grok if configured, otherwise Offline Demo Mode."""
    if settings.llm_enabled and not force_offline:
        return await analyze_with_llm(
            thread,
            settings,
            input_mode=input_mode,
            client=client,
        )
    return analyze_offline(thread, input_mode=input_mode)
