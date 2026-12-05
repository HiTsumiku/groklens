"""X (Twitter) thread fetcher with Guest GraphQL TweetDetail primary and Syndication fallback."""

from __future__ import annotations

import html
import json
import math
import re
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlencode

import httpx

from groklens.db import Database
from groklens.models import (
    FetchError,
    FetchErrorCode,
    ThreadContext,
    TweetAuthor,
    TweetEntities,
    TweetItem,
    TweetMedia,
    TweetMetrics,
)

# Public X web client bearer token (embedded in X's public web bundle)
PUBLIC_BEARER_TOKEN = (
    "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs"
    "%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)

TWEET_DETAIL_QUERY_IDS = (
    "xOhkmRac04YFZmOzU9PJHg",
    "VWFGPVAGkZMGrKGe3GFFnA",
)

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

GRAPHQL_FEATURES: dict[str, bool] = {
    "rweb_tipjar_consumption_enabled": True,
    "responsive_web_graphql_exclude_directive_enabled": True,
    "verified_phone_label_enabled": False,
    "creator_subscriptions_tweet_preview_api_enabled": True,
    "responsive_web_graphql_timeline_navigation_enabled": True,
    "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
    "communities_web_enable_tweet_community_results_fetch": True,
    "c9s_tweet_anatomy_moderator_badge_enabled": True,
    "articles_preview_enabled": True,
    "responsive_web_edit_tweet_api_enabled": True,
    "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
    "view_counts_everywhere_api_enabled": True,
    "longform_notetweets_consumption_enabled": True,
    "responsive_web_twitter_article_tweet_consumption_enabled": True,
    "tweet_awards_web_tipping_enabled": False,
    "creator_subscriptions_quote_tweet_preview_api_enabled": False,
    "freedom_of_speech_not_reach_fetch_enabled": True,
    "standardized_nudges_misinfo": True,
    "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
    "rweb_video_timestamps_enabled": True,
    "longform_notetweets_rich_text_read_enabled": True,
    "longform_notetweets_inline_media_enabled": True,
    "responsive_web_enhance_cards_enabled": False,
}

GRAPHQL_FIELD_TOGGLES: dict[str, bool] = {
    "withArticleRichContentState": True,
    "withArticlePlainText": False,
    "withGrokAnalyze": False,
    "withDisallowedReplyControls": False,
}

_STATUS_URL_RE = re.compile(
    r"(?:https?://)?(?:(?:www|mobile|m)\.)?"
    r"(?:x\.com|twitter\.com|fxtwitter\.com|vxtwitter\.com|fixupx\.com|xcancel\.com)"
    r"/(?:[^/?#]+/status|i/web/status)/(\d+)",
    re.IGNORECASE,
)
_RAW_ID_RE = re.compile(r"^\s*(\d{1,25})\s*$")
_MAX_SNOWFLAKE_ID = (1 << 63) - 1
_BASE36_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"


def _validate_tweet_id_range(tweet_id: str) -> str:
    val = int(tweet_id)
    if val <= 0 or val > _MAX_SNOWFLAKE_ID:
        raise FetchError(
            FetchErrorCode.INVALID_URL,
            "Tweet status ID is out of valid 64-bit range.",
            details=f"ID: {tweet_id[:40]}",
            status_code=400,
        )
    return tweet_id


def parse_tweet_id(url_or_id: str) -> str:
    """Extract numeric tweet ID from an X/Twitter URL or raw status ID."""
    cleaned = (url_or_id or "").strip()
    if not cleaned:
        raise FetchError(
            FetchErrorCode.INVALID_URL,
            "Please provide an X post URL or numeric tweet ID.",
            status_code=400,
        )
    raw_match = _RAW_ID_RE.match(cleaned)
    if raw_match:
        return _validate_tweet_id_range(raw_match.group(1))

    url_match = _STATUS_URL_RE.search(cleaned)
    if url_match:
        return _validate_tweet_id_range(url_match.group(1))

    raise FetchError(
        FetchErrorCode.INVALID_URL,
        "Could not recognize a valid X/Twitter post URL or status ID.",
        details=f"Input: {cleaned[:120]}",
        status_code=400,
    )


def canonical_tweet_url(tweet_id: str, screen_name: Optional[str] = None) -> str:
    handle = (screen_name or "i/web").strip() or "i/web"
    if handle == "i/web":
        return f"https://x.com/i/web/status/{tweet_id}"
    return f"https://x.com/{handle}/status/{tweet_id}"


def compute_syndication_token(tweet_id: str) -> str:
    """Compute X syndication token: ((id / 1e15) * pi) in base-36 with '0' and '.' stripped."""
    num = (int(tweet_id) / 1e15) * math.pi
    if num <= 0:
        return ""

    int_part = int(num)
    frac_part = num - int_part

    int_digits: list[str] = []
    if int_part == 0:
        int_digits.append("0")
    else:
        n = int_part
        while n > 0:
            n, rem = divmod(n, 36)
            int_digits.append(_BASE36_ALPHABET[rem])
        int_digits.reverse()

    frac_digits: list[str] = []
    seen_nonzero = int_part > 0
    sig_digits = 0
    for _ in range(40):
        if frac_part <= 0.0:
            break
        frac_part *= 36.0
        digit = int(frac_part)
        if digit >= 36:
            digit = 35
        frac_part -= digit
        frac_digits.append(_BASE36_ALPHABET[digit])
        if digit != 0:
            seen_nonzero = True
        if seen_nonzero:
            sig_digits += 1
            if sig_digits >= 12:
                break

    rendered = "".join(int_digits) + ("." + "".join(frac_digits) if frac_digits else "")
    return rendered.replace("0", "").replace(".", "")


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _unwrap_tweet_result(node: Any) -> Optional[dict[str, Any]]:
    if not isinstance(node, dict):
        return None
    typename = node.get("__typename")
    if typename == "TweetWithVisibilityResults" and isinstance(node.get("tweet"), dict):
        return node["tweet"]
    if "tweet" in node and isinstance(node["tweet"], dict) and "legacy" not in node:
        return node["tweet"]
    if typename in ("TweetTombstone", "TweetUnavailable"):
        return None
    if "legacy" in node or "rest_id" in node:
        return node
    return None


def _parse_graphql_user(user_result: Any) -> TweetAuthor:
    if not isinstance(user_result, dict):
        return TweetAuthor()
    if user_result.get("__typename") == "UserWithVisibilityResults" and isinstance(user_result.get("user"), dict):
        user_result = user_result["user"]
    legacy = user_result.get("legacy") or {}
    core = user_result.get("core") or {}
    avatar = (
        (user_result.get("avatar") or {}).get("image_url")
        or legacy.get("profile_image_url_https")
    )
    return TweetAuthor(
        id=str(user_result.get("rest_id") or legacy.get("id_str") or ""),
        name=str(core.get("name") or legacy.get("name") or "Unknown"),
        screen_name=str(core.get("screen_name") or legacy.get("screen_name") or "unknown"),
        avatar_url=avatar,
        verified=bool(user_result.get("is_blue_verified") or legacy.get("verified")),
    )


def _parse_graphql_entities(legacy: dict[str, Any]) -> TweetEntities:
    raw_entities = legacy.get("entities") or {}
    hashtags = [
        str(h["text"])
        for h in raw_entities.get("hashtags") or []
        if isinstance(h, dict) and h.get("text")
    ]
    mentions = [
        str(m["screen_name"])
        for m in raw_entities.get("user_mentions") or []
        if isinstance(m, dict) and m.get("screen_name")
    ]
    urls = [
        str(u.get("expanded_url") or u.get("url"))
        for u in raw_entities.get("urls") or []
        if isinstance(u, dict) and (u.get("expanded_url") or u.get("url"))
    ]
    return TweetEntities(hashtags=hashtags, mentions=mentions, urls=urls)


def _parse_graphql_media(legacy: dict[str, Any]) -> list[TweetMedia]:
    ext = (legacy.get("extended_entities") or {}).get("media") or (legacy.get("entities") or {}).get("media") or []
    media_items: list[TweetMedia] = []
    for item in ext:
        if not isinstance(item, dict):
            continue
        m_type = str(item.get("type") or "photo")
        url = str(item.get("media_url_https") or item.get("url") or "")
        if m_type in ("video", "animated_gif"):
            variants = ((item.get("video_info") or {}).get("variants")) or []
            mp4s = [v for v in variants if isinstance(v, dict) and v.get("content_type") == "video/mp4" and v.get("url")]
            if mp4s:
                mp4s.sort(key=lambda v: _safe_int(v.get("bitrate")), reverse=True)
                url = str(mp4s[0]["url"])
        if url:
            media_items.append(
                TweetMedia(
                    type=m_type,
                    url=url,
                    alt_text=item.get("ext_alt_text"),
                )
            )
    return media_items


def _parse_graphql_tweet(node: Any, depth: int = 0) -> Optional[TweetItem]:
    raw = _unwrap_tweet_result(node)
    if not raw:
        return None
    legacy = raw.get("legacy") or {}
    tweet_id = str(raw.get("rest_id") or legacy.get("id_str") or "")
    if not tweet_id:
        return None

    # Prefer long-form note tweet text when available
    note_text = (
        ((raw.get("note_tweet") or {}).get("note_tweet_results") or {})
        .get("result", {})
        .get("text")
    )
    text = html.unescape(str(note_text or legacy.get("full_text") or legacy.get("text") or "")).strip()

    user_result = ((raw.get("core") or {}).get("user_results") or {}).get("result")
    author = _parse_graphql_user(user_result)

    views_count = _safe_int((raw.get("views") or {}).get("count"))
    metrics = TweetMetrics(
        likes=_safe_int(legacy.get("favorite_count")),
        retweets=_safe_int(legacy.get("retweet_count")),
        replies=_safe_int(legacy.get("reply_count")),
        quotes=_safe_int(legacy.get("quote_count")),
        bookmarks=_safe_int(legacy.get("bookmark_count")),
        views=views_count,
    )

    quoted_tweet: Optional[TweetItem] = None
    if depth < 2:
        quoted_raw = (raw.get("quoted_status_result") or {}).get("result")
        if quoted_raw:
            quoted_tweet = _parse_graphql_tweet(quoted_raw, depth=depth + 1)

    return TweetItem(
        id=tweet_id,
        text=text,
        created_at=legacy.get("created_at"),
        lang=legacy.get("lang"),
        author=author,
        metrics=metrics,
        entities=_parse_graphql_entities(legacy),
        media=_parse_graphql_media(legacy),
        in_reply_to_status_id=(
            str(legacy["in_reply_to_status_id_str"])
            if legacy.get("in_reply_to_status_id_str")
            else None
        ),
        conversation_id=(
            str(legacy["conversation_id_str"])
            if legacy.get("conversation_id_str")
            else None
        ),
        quoted_tweet=quoted_tweet,
    )


def _extract_entries_from_graphql(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = payload.get("data") or {}
    convo = data.get("threaded_conversation_with_instructions") or {}
    instructions = convo.get("instructions") or []
    entries: list[dict[str, Any]] = []
    for inst in instructions:
        if not isinstance(inst, dict):
            continue
        if isinstance(inst.get("entries"), list):
            entries.extend(e for e in inst["entries"] if isinstance(e, dict))
        if isinstance(inst.get("moduleItems"), list):
            for mod_item in inst["moduleItems"]:
                if isinstance(mod_item, dict):
                    entries.append({"content": mod_item.get("item") or mod_item})
    return entries


def _tweets_from_entry(entry: dict[str, Any]) -> list[tuple[str, TweetItem]]:
    """Extract (entry_id, TweetItem) pairs from a GraphQL timeline entry."""
    entry_id = str(entry.get("entryId") or "")
    content = entry.get("content") or {}
    results: list[tuple[str, TweetItem]] = []

    # Direct itemContent (TimelineTimelineItem)
    item_content = content.get("itemContent") or {}
    tweet_res = (item_content.get("tweet_results") or {}).get("result")
    if tweet_res:
        parsed = _parse_graphql_tweet(tweet_res)
        if parsed:
            results.append((entry_id, parsed))

    # Module items (TimelineTimelineModule, e.g. conversationthread-*)
    for mod_item in content.get("items") or []:
        if not isinstance(mod_item, dict):
            continue
        sub_entry_id = str(mod_item.get("entryId") or entry_id)
        inner_item = mod_item.get("item") or {}
        inner_content = inner_item.get("itemContent") or {}
        sub_res = (inner_content.get("tweet_results") or {}).get("result")
        if sub_res:
            parsed = _parse_graphql_tweet(sub_res)
            if parsed:
                results.append((sub_entry_id, parsed))

    return results


def parse_graphql_tweet_detail(
    payload: dict[str, Any],
    focal_tweet_id: str,
    url: Optional[str] = None,
) -> ThreadContext:
    """Parse X GraphQL TweetDetail JSON into a ThreadContext."""
    if not isinstance(payload, dict):
        raise FetchError(FetchErrorCode.PARSE_ERROR, "Invalid GraphQL response payload.")

    errors = payload.get("errors")
    if isinstance(errors, list) and errors and not payload.get("data"):
        msg = str(errors[0].get("message") or "GraphQL error")
        lower = msg.lower()
        code = FetchErrorCode.NOT_FOUND if "not found" in lower or "deleted" in lower else FetchErrorCode.UPSTREAM_BLOCKED
        raise FetchError(code, f"X GraphQL returned an error: {msg}")

    entries = _extract_entries_from_graphql(payload)
    ordered_tweets: list[tuple[str, TweetItem]] = []
    by_id: dict[str, TweetItem] = {}

    for entry in entries:
        for entry_id, tweet in _tweets_from_entry(entry):
            if tweet.id not in by_id:
                by_id[tweet.id] = tweet
                ordered_tweets.append((entry_id, tweet))

    # Fallback if response used single tweetResult
    if focal_tweet_id not in by_id:
        single = ((payload.get("data") or {}).get("tweetResult") or {}).get("result")
        if single:
            parsed = _parse_graphql_tweet(single)
            if parsed:
                by_id[parsed.id] = parsed
                ordered_tweets.append((f"tweet-{parsed.id}", parsed))

    focal = by_id.get(focal_tweet_id)
    if not focal:
        raise FetchError(
            FetchErrorCode.NOT_FOUND,
            f"Post {focal_tweet_id} was not found or is unavailable to guest access.",
            status_code=404,
        )

    focal_idx = next(
        (idx for idx, (_, t) in enumerate(ordered_tweets) if t.id == focal_tweet_id),
        0,
    )

    # Reconstruct parent chain: walk in_reply_to_status_id backwards first, then fall back to earlier tweets
    parent_chain: list[TweetItem] = []
    parent_ids: set[str] = set()
    cur_parent_id = focal.in_reply_to_status_id
    guard = 0
    while cur_parent_id and cur_parent_id in by_id and cur_parent_id not in parent_ids and guard < 25:
        parent_tweet = by_id[cur_parent_id]
        parent_chain.append(parent_tweet)
        parent_ids.add(cur_parent_id)
        cur_parent_id = parent_tweet.in_reply_to_status_id
        guard += 1
    parent_chain.reverse()

    if not parent_chain and focal_idx > 0:
        for _, candidate in ordered_tweets[:focal_idx]:
            if candidate.id != focal.id and candidate.id not in parent_ids:
                parent_chain.append(candidate)
                parent_ids.add(candidate.id)

    # Reconstruct author's self-thread following the focal tweet
    self_thread: list[TweetItem] = []
    focal_author_id = focal.author.id
    focal_handle = focal.author.screen_name.lower()
    chain_ids: set[str] = {focal.id, *parent_ids}

    for _, candidate in ordered_tweets[focal_idx + 1 :]:
        if candidate.id in chain_ids:
            continue
        same_author = (
            (focal_author_id and candidate.author.id == focal_author_id)
            or (focal_handle and candidate.author.screen_name.lower() == focal_handle)
        )
        if same_author and (
            candidate.in_reply_to_status_id in chain_ids
            or candidate.conversation_id == (focal.conversation_id or focal.id)
        ):
            self_thread.append(candidate)
            chain_ids.add(candidate.id)

    resolved_url = url or canonical_tweet_url(focal.id, focal.author.screen_name)
    return ThreadContext(
        source="graphql",
        tweet_id=focal.id,
        url=resolved_url,
        focal_tweet=focal,
        parent_chain=parent_chain,
        self_thread=self_thread,
        quoted_tweet=focal.quoted_tweet,
        fetched_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        cached=False,
    )


def _parse_syndication_tweet_item(data: dict[str, Any], depth: int = 0) -> Optional[TweetItem]:
    if not isinstance(data, dict):
        return None
    tweet_id = str(data.get("id_str") or data.get("id") or "")
    text = html.unescape(str(data.get("text") or "")).strip()
    if not tweet_id or not text:
        return None

    user = data.get("user") or {}
    author = TweetAuthor(
        id=str(user.get("id_str") or user.get("id") or ""),
        name=str(user.get("name") or "Unknown"),
        screen_name=str(user.get("screen_name") or "unknown"),
        avatar_url=user.get("profile_image_url_https"),
        verified=bool(user.get("verified") or user.get("is_blue_verified")),
    )

    raw_entities = data.get("entities") or {}
    entities = TweetEntities(
        hashtags=[
            str(h["text"])
            for h in raw_entities.get("hashtags") or []
            if isinstance(h, dict) and h.get("text")
        ],
        mentions=[
            str(m["screen_name"])
            for m in raw_entities.get("user_mentions") or []
            if isinstance(m, dict) and m.get("screen_name")
        ],
        urls=[
            str(u.get("expanded_url") or u.get("url"))
            for u in raw_entities.get("urls") or []
            if isinstance(u, dict) and (u.get("expanded_url") or u.get("url"))
        ],
    )

    media_items: list[TweetMedia] = []
    for m in data.get("mediaDetails") or []:
        if isinstance(m, dict) and m.get("media_url_https"):
            media_items.append(
                TweetMedia(
                    type=str(m.get("type") or "photo"),
                    url=str(m["media_url_https"]),
                    alt_text=m.get("ext_alt_text"),
                )
            )
    if not media_items:
        for p in data.get("photos") or []:
            if isinstance(p, dict) and p.get("url"):
                media_items.append(TweetMedia(type="photo", url=str(p["url"])))

    metrics = TweetMetrics(
        likes=_safe_int(data.get("favorite_count")),
        retweets=_safe_int(data.get("retweet_count")),
        replies=_safe_int(data.get("conversation_count") or data.get("reply_count")),
        quotes=_safe_int(data.get("quote_count")),
        views=_safe_int(data.get("views_count")),
    )

    quoted: Optional[TweetItem] = None
    if depth < 2 and isinstance(data.get("quoted_tweet"), dict):
        quoted = _parse_syndication_tweet_item(data["quoted_tweet"], depth=depth + 1)

    parent_id = data.get("in_reply_to_status_id_str")
    if not parent_id and isinstance(data.get("parent"), dict):
        parent_id = data["parent"].get("id_str")

    return TweetItem(
        id=tweet_id,
        text=text,
        created_at=data.get("created_at"),
        lang=data.get("lang"),
        author=author,
        metrics=metrics,
        entities=entities,
        media=media_items,
        in_reply_to_status_id=str(parent_id) if parent_id else None,
        conversation_id=str(data.get("conversation_id_str")) if data.get("conversation_id_str") else None,
        quoted_tweet=quoted,
    )


def parse_syndication_tweet(
    payload: dict[str, Any],
    tweet_id: str,
    url: Optional[str] = None,
) -> ThreadContext:
    """Parse X cdn.syndication.twimg.com JSON into a ThreadContext."""
    if not isinstance(payload, dict) or not payload.get("text"):
        typename = payload.get("__typename") if isinstance(payload, dict) else None
        if typename == "TweetTombstone":
            raise FetchError(
                FetchErrorCode.NOT_FOUND,
                f"Post {tweet_id} is deleted or unavailable.",
                status_code=404,
            )
        raise FetchError(
            FetchErrorCode.PARSE_ERROR,
            "Syndication response did not contain post text.",
        )

    focal = _parse_syndication_tweet_item(payload)
    if not focal:
        raise FetchError(FetchErrorCode.PARSE_ERROR, "Unable to parse syndication post payload.")

    parent_chain: list[TweetItem] = []
    cur = payload.get("parent")
    guard = 0
    while isinstance(cur, dict) and guard < 15:
        parent_item = _parse_syndication_tweet_item(cur)
        if parent_item and parent_item.id != focal.id:
            parent_chain.append(parent_item)
        cur = cur.get("parent")
        guard += 1
    parent_chain.reverse()

    resolved_url = url or canonical_tweet_url(focal.id, focal.author.screen_name)
    return ThreadContext(
        source="syndication",
        tweet_id=focal.id,
        url=resolved_url,
        focal_tweet=focal,
        parent_chain=parent_chain,
        self_thread=[],
        quoted_tweet=focal.quoted_tweet,
        fetched_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        cached=False,
    )


class XThreadFetcher:
    """Fetches X threads without an X account using Guest GraphQL + Syndication fallback."""

    def __init__(
        self,
        *,
        db: Optional[Database] = None,
        timeout_seconds: float = 15.0,
        client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.db = db
        self.timeout_seconds = timeout_seconds
        self._external_client = client

    def _base_headers(self) -> dict[str, str]:
        return {
            "User-Agent": BROWSER_USER_AGENT,
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
        }

    async def _activate_guest_token(self, client: httpx.AsyncClient) -> str:
        headers = {
            **self._base_headers(),
            "Authorization": f"Bearer {PUBLIC_BEARER_TOKEN}",
        }
        last_err: Optional[FetchError] = None
        for endpoint in (
            "https://api.twitter.com/1.1/guest/activate.json",
            "https://api.x.com/1.1/guest/activate.json",
        ):
            try:
                resp = await client.post(endpoint, headers=headers)
            except httpx.TimeoutException as exc:
                last_err = FetchError(
                    FetchErrorCode.TIMEOUT,
                    "Timed out while activating X guest token.",
                    details=str(exc),
                    status_code=504,
                )
                continue
            except httpx.HTTPError as exc:
                last_err = FetchError(
                    FetchErrorCode.NETWORK_ERROR,
                    "Network error while contacting X guest activation endpoint.",
                    details=str(exc),
                    status_code=502,
                )
                continue

            if resp.status_code == 429:
                last_err = FetchError(
                    FetchErrorCode.RATE_LIMITED,
                    "X guest token endpoint rate-limited this server.",
                    status_code=429,
                )
                continue
            if resp.status_code in (401, 403):
                last_err = FetchError(
                    FetchErrorCode.UPSTREAM_BLOCKED,
                    f"X guest activation rejected request (HTTP {resp.status_code}).",
                    details=resp.text[:250],
                    status_code=502,
                )
                continue
            if resp.status_code >= 400:
                last_err = FetchError(
                    FetchErrorCode.UPSTREAM_BLOCKED,
                    f"X guest activation failed (HTTP {resp.status_code}).",
                    details=resp.text[:250],
                    status_code=502,
                )
                continue

            try:
                token = str(resp.json().get("guest_token") or "")
            except ValueError as exc:
                last_err = FetchError(
                    FetchErrorCode.PARSE_ERROR,
                    "Invalid JSON from X guest activation endpoint.",
                    details=str(exc),
                )
                continue
            if token:
                return token

        raise last_err or FetchError(
            FetchErrorCode.UPSTREAM_BLOCKED,
            "Failed to obtain X guest token.",
        )

    async def fetch_via_graphql(
        self,
        client: httpx.AsyncClient,
        tweet_id: str,
        url: Optional[str] = None,
    ) -> ThreadContext:
        guest_token = await self._activate_guest_token(client)
        variables = {
            "focalTweetId": tweet_id,
            "with_rux_injections": False,
            "rankingMode": "Relevance",
            "includePromotedContent": True,
            "withCommunity": True,
            "withQuickPromoteEligibilityTweetFields": True,
            "withBirdwatchNotes": True,
            "withVoice": True,
        }
        query_string = urlencode(
            {
                "variables": json.dumps(variables, separators=(",", ":")),
                "features": json.dumps(GRAPHQL_FEATURES, separators=(",", ":")),
                "fieldToggles": json.dumps(GRAPHQL_FIELD_TOGGLES, separators=(",", ":")),
            }
        )
        headers = {
            **self._base_headers(),
            "Authorization": f"Bearer {PUBLIC_BEARER_TOKEN}",
            "x-guest-token": guest_token,
            "x-twitter-active-user": "yes",
            "x-twitter-client-language": "en",
            "content-type": "application/json",
            "Referer": f"https://x.com/i/web/status/{tweet_id}",
        }

        last_err: Optional[FetchError] = None
        for query_id in TWEET_DETAIL_QUERY_IDS:
            for host in ("https://api.x.com", "https://api.twitter.com"):
                endpoint = f"{host}/graphql/{query_id}/TweetDetail?{query_string}"
                try:
                    resp = await client.get(endpoint, headers=headers)
                except httpx.TimeoutException as exc:
                    last_err = FetchError(
                        FetchErrorCode.TIMEOUT,
                        "Timed out waiting for X GraphQL TweetDetail.",
                        details=str(exc),
                        status_code=504,
                    )
                    continue
                except httpx.HTTPError as exc:
                    last_err = FetchError(
                        FetchErrorCode.NETWORK_ERROR,
                        "Network error calling X GraphQL TweetDetail.",
                        details=str(exc),
                        status_code=502,
                    )
                    continue

                if resp.status_code == 404:
                    last_err = FetchError(
                        FetchErrorCode.UPSTREAM_BLOCKED,
                        f"GraphQL TweetDetail endpoint returned HTTP 404 for query {query_id}.",
                    )
                    continue
                if resp.status_code == 429:
                    raise FetchError(
                        FetchErrorCode.RATE_LIMITED,
                        "X GraphQL rate-limited this server.",
                        status_code=429,
                    )
                if resp.status_code in (401, 403):
                    last_err = FetchError(
                        FetchErrorCode.UPSTREAM_BLOCKED,
                        f"X GraphQL blocked guest request (HTTP {resp.status_code}).",
                        details=resp.text[:250],
                    )
                    continue
                if resp.status_code >= 400:
                    last_err = FetchError(
                        FetchErrorCode.UPSTREAM_BLOCKED,
                        f"X GraphQL returned HTTP {resp.status_code}.",
                        details=resp.text[:250],
                    )
                    continue

                try:
                    payload = resp.json()
                except ValueError as exc:
                    last_err = FetchError(
                        FetchErrorCode.PARSE_ERROR,
                        "Non-JSON response from X GraphQL TweetDetail.",
                        details=str(exc),
                    )
                    continue

                return parse_graphql_tweet_detail(payload, tweet_id, url=url)

        raise last_err or FetchError(
            FetchErrorCode.UPSTREAM_BLOCKED,
            "Unable to fetch post via X GraphQL.",
        )

    async def _fetch_syndication_payload(
        self,
        client: httpx.AsyncClient,
        tweet_id: str,
    ) -> dict[str, Any]:
        token = compute_syndication_token(tweet_id)
        endpoint = f"https://cdn.syndication.twimg.com/tweet-result?id={tweet_id}&lang=en&token={token}"
        headers = {
            **self._base_headers(),
            "Referer": "https://platform.twitter.com/",
        }
        try:
            resp = await client.get(endpoint, headers=headers)
        except httpx.TimeoutException as exc:
            raise FetchError(
                FetchErrorCode.TIMEOUT,
                "Timed out waiting for X syndication fallback.",
                details=str(exc),
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise FetchError(
                FetchErrorCode.NETWORK_ERROR,
                "Network error contacting X syndication fallback.",
                details=str(exc),
                status_code=502,
            ) from exc

        if resp.status_code == 400:
            raise FetchError(
                FetchErrorCode.NOT_FOUND,
                f"Post {tweet_id} was rejected as invalid or unavailable (HTTP 400).",
                details=resp.text[:250],
                status_code=404,
            )
        if resp.status_code == 404:
            raise FetchError(
                FetchErrorCode.NOT_FOUND,
                f"Post {tweet_id} not found on syndication endpoint (HTTP 404).",
                status_code=404,
            )
        if resp.status_code == 429:
            raise FetchError(
                FetchErrorCode.RATE_LIMITED,
                "X syndication endpoint rate-limited this server (HTTP 429).",
                status_code=429,
            )
        if resp.status_code >= 400:
            raise FetchError(
                FetchErrorCode.UPSTREAM_BLOCKED,
                f"X syndication endpoint returned HTTP {resp.status_code}.",
                details=resp.text[:250],
                status_code=502,
            )

        try:
            payload = resp.json()
        except ValueError as exc:
            raise FetchError(
                FetchErrorCode.PARSE_ERROR,
                "Invalid JSON from X syndication endpoint.",
                details=str(exc),
            ) from exc
        return payload

    async def fetch_via_syndication(
        self,
        client: httpx.AsyncClient,
        tweet_id: str,
        url: Optional[str] = None,
        *,
        max_parent_hops: int = 8,
    ) -> ThreadContext:
        payload = await self._fetch_syndication_payload(client, tweet_id)
        ctx = parse_syndication_tweet(payload, tweet_id, url=url)

        # Syndication embeds at most 1 parent object; walk in_reply_to_status_id_str upward
        # for multi-level reply chains while stopping cleanly if an ancestor is missing.
        seen_ids = {ctx.focal_tweet.id, *(p.id for p in ctx.parent_chain)}
        older_parents: list[TweetItem] = []
        next_parent_id = (
            ctx.parent_chain[0].in_reply_to_status_id
            if ctx.parent_chain
            else ctx.focal_tweet.in_reply_to_status_id
        )
        hops = 0
        while next_parent_id and next_parent_id not in seen_ids and hops < max_parent_hops:
            seen_ids.add(next_parent_id)
            try:
                parent_payload = await self._fetch_syndication_payload(client, next_parent_id)
                parent_item = _parse_syndication_tweet_item(parent_payload)
            except FetchError:
                break
            if not parent_item:
                break
            older_parents.append(parent_item)
            next_parent_id = parent_item.in_reply_to_status_id
            hops += 1

        if older_parents:
            older_parents.reverse()
            ctx.parent_chain = [*older_parents, *ctx.parent_chain]

        return ctx

    async def fetch(self, url_or_id: str, *, use_cache: bool = True) -> ThreadContext:
        """Fetch an X post/thread by URL or ID, caching successful results in SQLite."""
        tweet_id = parse_tweet_id(url_or_id)
        input_url = (
            url_or_id.strip()
            if url_or_id.strip().startswith(("http://", "https://"))
            else canonical_tweet_url(tweet_id)
        )

        if use_cache and self.db is not None:
            cached = self.db.get_cached_thread(tweet_id)
            if cached is not None:
                return cached

        async def _run(client: httpx.AsyncClient) -> ThreadContext:
            graphql_err: Optional[FetchError] = None
            try:
                return await self.fetch_via_graphql(client, tweet_id, url=input_url)
            except FetchError as exc:
                graphql_err = exc

            try:
                return await self.fetch_via_syndication(client, tweet_id, url=input_url)
            except FetchError as synd_err:
                # Prefer NOT_FOUND if both report missing, otherwise surface detailed failure
                if synd_err.code == FetchErrorCode.NOT_FOUND:
                    raise synd_err
                details = (
                    f"GraphQL: {graphql_err.message if graphql_err else 'failed'} | "
                    f"Syndication: {synd_err.message}"
                )
                raise FetchError(
                    synd_err.code,
                    (
                        "Unable to retrieve post from X via Guest GraphQL or Syndication. "
                        "You can paste the post text directly instead."
                    ),
                    details=details,
                    status_code=synd_err.status_code,
                ) from synd_err

        if self._external_client is not None:
            thread = await _run(self._external_client)
        else:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_seconds),
                follow_redirects=True,
            ) as client:
                thread = await _run(client)

        if self.db is not None:
            self.db.save_cached_thread(thread)
        return thread
