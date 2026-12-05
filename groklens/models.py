"""Pydantic data models and typed errors for GrokLens."""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


class FetchErrorCode(str, Enum):
    INVALID_URL = "invalid_url"
    NOT_FOUND = "not_found"
    UPSTREAM_BLOCKED = "upstream_blocked"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    PARSE_ERROR = "parse_error"


class FetchError(Exception):
    """Typed, user-friendly fetch error returned when X retrieval fails."""

    def __init__(
        self,
        code: FetchErrorCode,
        message: str,
        *,
        details: Optional[str] = None,
        status_code: int = 502,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.status_code = status_code

    def to_dict(self) -> dict[str, object]:
        return {
            "error": self.code.value,
            "message": self.message,
            "details": self.details,
            "paste_fallback_recommended": True,
        }


class TweetAuthor(BaseModel):
    id: str = ""
    name: str = "Unknown"
    screen_name: str = "unknown"
    avatar_url: Optional[str] = None
    verified: bool = False


class TweetMetrics(BaseModel):
    likes: int = 0
    retweets: int = 0
    replies: int = 0
    quotes: int = 0
    bookmarks: int = 0
    views: int = 0


class TweetEntities(BaseModel):
    hashtags: list[str] = Field(default_factory=list)
    mentions: list[str] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)


class TweetMedia(BaseModel):
    type: str = "photo"
    url: str = ""
    alt_text: Optional[str] = None


class TweetItem(BaseModel):
    id: str
    text: str
    created_at: Optional[str] = None
    lang: Optional[str] = None
    author: TweetAuthor = Field(default_factory=TweetAuthor)
    metrics: TweetMetrics = Field(default_factory=TweetMetrics)
    entities: TweetEntities = Field(default_factory=TweetEntities)
    media: list[TweetMedia] = Field(default_factory=list)
    in_reply_to_status_id: Optional[str] = None
    conversation_id: Optional[str] = None
    quoted_tweet: Optional["TweetItem"] = None


TweetItem.model_rebuild()


class ThreadContext(BaseModel):
    source: Literal["graphql", "syndication", "pasted"]
    tweet_id: str
    url: str
    focal_tweet: TweetItem
    parent_chain: list[TweetItem] = Field(default_factory=list)
    self_thread: list[TweetItem] = Field(default_factory=list)
    quoted_tweet: Optional[TweetItem] = None
    fetched_at: str
    cached: bool = False

    def all_tweets(self) -> list[TweetItem]:
        """Return conversation tweets in chronological reading order."""
        items: list[TweetItem] = []
        seen: set[str] = set()
        for t in [*self.parent_chain, self.focal_tweet, *self.self_thread]:
            if t.id not in seen:
                seen.add(t.id)
                items.append(t)
        return items


class NotableClaim(BaseModel):
    claim: str
    stance: Literal["factual", "opinion", "prediction", "speculative", "disputed"] = "opinion"
    evidence_hint: Optional[str] = None


class SentimentResult(BaseModel):
    label: Literal["positive", "negative", "neutral", "mixed"] = "neutral"
    score: float = Field(default=0.0, ge=-1.0, le=1.0)
    rationale: str = ""


class ReportEntities(BaseModel):
    people: list[str] = Field(default_factory=list)
    orgs: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)


class ThreadStats(BaseModel):
    post_count: int = 1
    parent_count: int = 0
    self_thread_count: int = 0
    has_quoted: bool = False
    total_likes: int = 0
    total_retweets: int = 0
    total_replies: int = 0
    total_views: int = 0
    word_count: int = 0
    char_count: int = 0
    hashtags: list[str] = Field(default_factory=list)
    mentions: list[str] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)


class IntelligenceReport(BaseModel):
    id: str
    source_url: str
    tweet_id: Optional[str] = None
    input_mode: Literal["url", "text"] = "url"
    analysis_mode: Literal["grok", "offline"] = "offline"
    model: str = "offline-extractive-v1"
    mode_notice: str = "Offline demo mode — no LLM_API_KEY set (using local extractive summary)"
    tldr: str
    key_points: list[str] = Field(default_factory=list)
    notable_claims: list[NotableClaim] = Field(default_factory=list)
    sentiment: SentimentResult = Field(default_factory=SentimentResult)
    entities: ReportEntities = Field(default_factory=ReportEntities)
    why_it_matters: str = ""
    follow_up_questions: list[str] = Field(default_factory=list)
    stats: ThreadStats = Field(default_factory=ThreadStats)
    thread: Optional[ThreadContext] = None
    created_at: str


class ReportSummary(BaseModel):
    id: str
    source_url: str
    tweet_id: Optional[str] = None
    input_mode: str
    analysis_mode: str
    model: str
    author_handle: str
    author_name: str
    tldr: str
    sentiment_label: str
    post_count: int
    created_at: str


class FetchRequest(BaseModel):
    url_or_id: str = Field(..., min_length=1, max_length=500)
    use_cache: bool = True


class AnalyzeRequest(BaseModel):
    url_or_id: Optional[str] = Field(default=None, max_length=500)
    pasted_text: Optional[str] = Field(default=None, max_length=30000)
    use_cache: bool = True
    force_offline: bool = False
