# GrokLens — Round 2 Feasibility Audit & Verification Log

_Updated: 2026-12-05_

## Audit Plan

1. **Test suite baseline**: Run full `pytest` suite in `.venv` and record exact counts, timings, and warnings.
2. **Live fetch matrix**: Boot local `uvicorn` and test `POST /api/analyze` (`use_cache: false`) against real X posts across 7 categories (standalone viral, reply chain, quote tweet, author self-thread, long thread, non-English EN/ZH/JA, invalid/deleted/nonexistent IDs).
3. **GraphQL path reality check**: Probe `guest/activate.json` and GraphQL `TweetDetail` directly from this network with exact HTTP statuses and response bodies.
4. **Claim-by-claim verification**: Check every factual claim in `README.md`, `groklens/templates/*.html`, and `groklens/static/app.js` against observed behavior.
5. **Resource check**: Measure `VmRSS` / `VmHWM` of `uvicorn --workers 1` at idle, during uncached live fetch+analyze, and under 10 concurrent analyze requests; compare against `MemoryMax=512M`.
6. **Known fragility**: List concrete operational risks with severity.
7. **Part B fixes**: Patch defects proven by Part A, add/update tests, and re-run `pytest`.
8. **Part C copy & De-AI-ification**: Rewrite human-facing copy so claims match Part A/B evidence and remove AI clichés.

---

## Part A — Feasibility Audit

### A1. Test Suite Baseline
Command:
```bash
/data/home/groklens/.venv/bin/python -m pytest -v
```
Result:
- **13 passed, 2 warnings in 0.36s** (`test_analyzer.py`: 3, `test_api.py`: 4, `test_cli.py`: 1, `test_fetcher.py`: 5).
- Warnings are third-party deprecation warnings (`opentelemetry._logs` in FastAPI telemetry and `httpx` in Starlette `TestClient`).
- Note: All 13 baseline tests use local JSON fixtures or `httpx.MockTransport` — none hit live X or live xAI APIs.

### A2. Live Fetch Matrix
Tested against local `uvicorn groklens.web:app --host 127.0.0.1 --port 8911` via `POST /api/analyze` (`use_cache=false`, offline mode):

| Category | Target | HTTP | Source | Reconstructed Thread vs Expected | Report / Defects Observed |
| --- | --- | --- | --- | --- | --- |
| 1. Standalone viral | `https://x.com/karpathy/status/1886192184808149383` | 200 | `syndication` | `post_count=1`. Expected full post; **actual text truncated at 280 chars** (`"...with SuperWhisper"`) because syndication truncates long-form Note Tweets (`note_tweet` only carries `{id}`). `likes=38058`, `replies=1501`, `retweets=0`, `views=0` (syndication omits retweets/views). | TL;DR matches truncated focal text; sentiment `positive (0.33)` from `"good"`. |
| 2. Reply (parent chain) | `https://x.com/naval/status/1002104154737684480` | 200 | `syndication` | `post_count=2`, `parents=1` (`1002104083694501890`). Expected full ancestor chain back to thread root `1002103360646823936`; syndication payload embeds only **1** `parent` object even though `parent.in_reply_to_status_id_str` (`1002103969781448704`) exists. | TL;DR joins focal + 1 immediate parent. |
| 3. Quote tweet | `https://x.com/karpathy/status/1894099637218545984` | 200 | `syndication` | `post_count=1`, `quoted=True` (`@garrytan`, `1894063324582625732`). **Defects**: (a) Note Tweet truncated at 280 chars mid-word (`"...for agency? Are"`); (b) `&gt;` HTML entity not unescaped (`"Agency &gt; Intelligence"`). | **Defect**: `entities.people` extracted `"Are\nIntelligence"` because `_CAPITALIZED_PHRASE_RE` matched across `\n`. |
| 4. Author self-thread (root) | `https://x.com/naval/status/1002103360646823936` | 200 | `syndication` | `post_count=1`, `self_thread=0`. Expected ~39-post "How to Get Rich" self-thread; **actual is ONLY the 7-word hook** `"How to Get Rich (without getting lucky):"`. Syndication does not return downward replies. | Report only sees the title line (`neutral`, 6 words). Self-thread reconstruction does not work via syndication. |
| 5. Long thread (mid-thread) | `https://x.com/naval/status/1002103670400417792` | 200 | `syndication` | `post_count=2`, `parents=1` (`1002103627387813888`), `self_thread=0`. Expected full thread context; got only focal + 1 immediate parent. | Sensible summary of the 2 visible posts, missing the rest of the 39-post thread. |
| 6a. Non-English (ZH) | `https://x.com/ruanyf/status/1687079667332001792` | 200 | `syndication` | `post_count=1`, `lang=zh`, `likes=2003`, full text retrieved. | TL;DR extracted both sentences cleanly. **Defects**: (a) `"好"` matched inside `"最好"` and `"问题"` matched inside `"解决了这个问题"` -> `mixed (0.0)` for a clearly positive post; (b) `entities.topics` extracted whole Chinese clauses (`"最好有一个对话环境"`, `"解决了这个问题"`) due to `[\u4e00-\u9fff]{2,}` without segmentation. |
| 6b. Non-English (JA) | `https://x.com/yousuck2020/status/1081544630754103296` | 200 | `syndication` | `post_count=1`, `lang=ja`, `likes=1067437`, full text retrieved. | **Defect**: `_HASHTAG_RE` omitted Hiragana/Katakana so `#月に行くならお年玉` was also re-captured as `#月` in `entities.topics`. Offline sentiment has no Japanese lexicon (`突破` matched via ZH list). |
| 7a. Invalid URL | `https://x.com/not_valid_no_id` | 400 | — | `error: "invalid_url"`, `paste_fallback_recommended: true`. | Correct. |
| 7b. Invalid ID | `abc123` | 400 | — | `error: "invalid_url"`, `paste_fallback_recommended: true`. | Correct. |
| 7c. Deleted tweet | `https://x.com/realDonaldTrump/status/869766994899468288` | 404 | — | Syndication returned `TweetTombstone` -> `error: "not_found"`. | Correct. |
| 7d. Nonexistent (valid int64) | `https://x.com/jack/status/1234567890123456789` | 404 | — | Syndication returned HTTP 404 -> `error: "not_found"`. | Correct. |
| 7e. Out-of-range numeric ID | `https://x.com/jack/status/9999999999999999999` | **502** | — | **Defect**: `> 2^63-1` accepted by regex; GraphQL 404; Syndication returned `HTTP 400 {"error":"Bad request."}`; fetcher mapped 400 to `UPSTREAM_BLOCKED` (`502`) instead of `invalid_url` (`400`) / `not_found`. | Wrong error type & status code. |

### A3. GraphQL Path Reality Check
Direct probe of `guest/activate.json` and `TweetDetail`:
- `POST https://api.twitter.com/1.1/guest/activate.json` -> **HTTP 200** (`{"guest_token":"2129063176788480104"}`)
- `POST https://api.x.com/1.1/guest/activate.json` -> **HTTP 200** (`{"guest_token":"2129063177123971130"}`)
- `GET https://api.x.com/graphql/xOhkmRac04YFZmOzU9PJHg/TweetDetail?...` -> **HTTP 404** (empty body)
- `GET https://api.twitter.com/graphql/xOhkmRac04YFZmOzU9PJHg/TweetDetail?...` -> **HTTP 404** (empty body)
- `GET https://api.x.com/graphql/VWFGPVAGkZMGrKGe3GFFnA/TweetDetail?...` -> **HTTP 404** (empty body)
- `GET https://api.twitter.com/graphql/VWFGPVAGkZMGrKGe3GFFnA/TweetDetail?...` -> **HTTP 404** (empty body)
- Even probing the current Relay query ID `pyHCkM-yACMjHTdPLXruSQ` extracted from `https://x.com/jack/status/20` SSR HTML returned **HTTP 404** on `api.x.com`, `x.com/i/api/graphql`, and `api.twitter.com`.
- `TweetResultByRestId` (`KgLDclTjGkTlLV7gznkpcA`) returned **HTTP 422** `GRAPHQL_VALIDATION_FAILED` (requires Relay-specific `__relay_internal__pv__*` parameters and returns only a single tweet, not a conversation tree).

**Assessment**:
The Guest GraphQL `TweetDetail` path is **effectively dead** from this network — 100% of live fetches fall back to `cdn.syndication.twimg.com/tweet-result` after wasting 5 doomed HTTP calls (1 guest-activate + 4 `TweetDetail` 404s, adding ~0.4–0.5s total latency).
Because `cdn.syndication.twimg.com/tweet-result` returns only the focal post, its quoted post, and at most 1 embedded `parent` object (plus `in_reply_to_status_id_str`), **full author self-thread reconstruction (`self_thread`) from an X URL does not work today**. Multi-hop parent chains (`parent_chain`) only work if the fetcher explicitly walks `in_reply_to_status_id_str` across syndication calls.

### A4. Claim-by-Claim Verification

| Source | Claim | Verdict | Evidence |
| --- | --- | --- | --- |
| `README.md` badge | `Python 3.11+` | **PARTIALLY TRUE** | `pyproject.toml` specifies `requires-python = ">=3.10"`; Dockerfile uses `python:3.13-slim`. |
| `README.md` badge | `Tests-13_passing` | **VERIFIED** | `pytest` passed 13/13 before Part B edits (will update count after Part B). |
| `README.md`, `index.html`, `app.js` | Reconstructs "focal post, parent chain, quoted post, and author self-thread" without an X account or API key | **PARTIALLY TRUE** | Focal + quoted post work via syndication (with 280-char Note Tweet truncation). Parent chain currently stops at 1 parent via syndication. **Author self-thread downward replies are never returned when GraphQL fails (100% of live runs).** Self-threads only work in Paste Text mode (blank-line separated). |
| `README.md` | Distills TL;DR, key points, notable claims with stance, EN/ZH sentiment, entities, why it matters, follow-up questions | **VERIFIED** | Both `analyze_offline` and `analyze_with_llm` populate all fields in `IntelligenceReport`. |
| `README.md` | Grok (`grok-4.7` via `https://api.x.ai/v1`) handles X vernacular, quote-post irony, reply chains, EN/中文 threads in strict JSON mode + 1x repair | **PARTIALLY TRUE** | `grok-4.7` is a real xAI model ID (`docs.x.ai`), strict JSON + 1x repair is implemented and verified with mocked HTTP in `test_llm_analyzer_with_json_repair`, but **not verified against a live xAI key** in this environment. |
| `README.md` | "uniquely positioned... Designed to plug directly into xAI Live Search / real-time X grounding" | **NOT TRUE (unimplemented)** | Live Search / grounding does not exist in the codebase (listed under Roadmap). |
| `README.md`, `index.html` | Offline demo mode: engagement- and position-weighted extractive analyzer + EN/中文 lexicon | **VERIFIED (with limits)** | Implemented in `analyzer.py`. Works as described, though syndication omits retweets/views (always `0`), ZH lexicon uses substring matching, and JA has no dedicated lexicon. |
| `README.md` Architecture | `1. Primary: X Guest GraphQL TweetDetail` -> `2. Fallback: CDN Syndication API` -> `3. Paste-Text Fallback` | **PARTIALLY TRUE** | Code tries GraphQL then Syndication, but GraphQL 404s 100% of the time; Paste-Text is a manual UI tab fallback, not an automatic fetcher step. |
| `README.md` | Configuration env vars, REST endpoints, CLI flags, web pages (`/`, `/r/{id}`, `/history`, `/healthz`) | **VERIFIED** | Verified against `config.py`, `web.py`, `cli.py`. |
| `README.md` (ZH) | Runs stably under a 512 MB memory limit | **VERIFIED** | Measured peak `VmHWM = 62.83 MB` (~12% of 512 MB). |

### A5. Resource Check
Measured `uvicorn groklens.web:app --workers 1` via `/proc/<pid>/status`:
- **Idle startup**: `VmRSS = 52.38 MB`, `VmSize = 64.90 MB`
- **After 1 uncached live fetch+analyze** (0.50s): `VmRSS = 58.14 MB`, `VmHWM = 58.14 MB`
- **After 1 cached analyze** (0.004s): `VmRSS = 58.15 MB`
- **After 10 concurrent pasted-text analyzes** (0.013s): `VmRSS = 58.16 MB`, `VmHWM = 58.16 MB`
- **After full 12-request live matrix**: `VmHWM = 62.83 MB`, `VmSize = 145.41 MB`

**Verdict**: `MemoryMax=512M` in `deploy/groklens.service` is **realistic and conservative** (~8x headroom).

### A6. Known Fragility Assessment
1. **Guest GraphQL `TweetDetail` 404s (High)**: Query IDs rotate and `TweetDetail` returns 404 for guest tokens. Every uncached URL fetch wastes 5 HTTP calls (`guest/activate.json` + 4 `TweetDetail` GETs) before falling back to syndication, and `self_thread` is never populated from live URLs.
2. **Undocumented `cdn.syndication.twimg.com` dependency (Medium-High)**: Truncates Note Tweets at 280 chars, omits `retweets`/`quotes`/`views`/`bookmarks` (all read `0`), returns no downward replies, and relies on reverse-engineered token math (`((id / 1e15) * pi)` base-36 float). X can alter or rate-limit it without notice.
3. **LLM daily cap consumed before fetch/validation (Medium — Bug)**: In `web.py`, `check_and_consume_llm_daily_cap` runs *before* `thread_fetcher.fetch()`, so failed fetches (`400`/`404`/`502`) consume daily LLM quota.
4. **Rate-limit check-then-increment race & `X-Forwarded-For` trust (Low-Medium)**: `rate_limit.py` calls `get_bucket_count` then `increment_bucket` in separate locks; `_client_ip` trusts `X-Forwarded-For` unconditionally if app is exposed without Caddy overwriting the header.
5. **SQLite single-process design & unbounded cache (Low)**: `threading.Lock()` only protects single-worker deployments (`--workers 1` in Dockerfile/systemd); `thread_cache` never expires stale rows.
6. **Out-of-range tweet ID error mapping & HTML entities & offline NLP edge cases (Medium — Bugs)**: Fixed in Part B below.

---

## Part B — Proven Fixes & Test Evidence

1. **Out-of-range tweet IDs & syndication HTTP 400 error mapping** (`groklens/fetcher.py`, `tests/test_fetcher.py`)
   - *Evidence*: `https://x.com/jack/status/9999999999999999999` previously returned HTTP `502 upstream_blocked` because `_RAW_ID_RE` / `_STATUS_URL_RE` accepted `> 2^63-1` IDs and syndication `HTTP 400 {"error":"Bad request."}` fell into the `>= 400` `UPSTREAM_BLOCKED` branch.
   - *Fix*: Enforced signed 64-bit Snowflake bounds (`1 <= id <= 9223372036854775807`) in `parse_tweet_id()` (`INVALID_URL`, HTTP 400), and mapped syndication `HTTP 400` to `FetchErrorCode.NOT_FOUND` (HTTP 404).
   - *Verification*: `test_parse_tweet_id_variants` + `test_syndication_html_unescape_http_400_and_parent_walk` pass; live `9999999999999999999` now returns `invalid_url` (400).

2. **Multi-hop parent-chain walk via syndication** (`groklens/fetcher.py`, `tests/test_fetcher.py`)
   - *Evidence*: Fetching `https://x.com/naval/status/1002104154737684480` returned only `parents=1` (`1002104083694501890`) because syndication embeds only 1 `parent` object even though `in_reply_to_status_id_str` points further up.
   - *Fix*: Added bounded upward walk (`max_parent_hops=8`) in `fetch_via_syndication()` following `in_reply_to_status_id`, stopping cleanly if an ancestor 404s.
   - *Verification*: `test_syndication_html_unescape_http_400_and_parent_walk` passes; live `naval/status/1002104154737684480` now reconstructs `parents=9` (`post_count=10`) in chronological order.

3. **HTML entity unescaping in tweet text** (`groklens/fetcher.py`, `tests/test_fetcher.py`)
   - *Evidence*: `karpathy/status/1894099637218545984` returned `"Agency &gt; Intelligence"`.
   - *Fix*: Applied `html.unescape()` in `_parse_graphql_tweet()` and `_parse_syndication_tweet_item()`.
   - *Verification*: Live `1894099637218545984` now renders `"Agency > Intelligence"`.

4. **Offline analyzer NLP defects** (`groklens/analyzer.py`, `tests/test_analyzer.py`)
   - *Evidence*: Cross-newline `"Are\nIntelligence"` matched `entities.people`; Japanese `#月に行くならお年玉` was split into `#月`; Chinese `"最好...解决了这个问题"` scored `"mixed"` due to substring `"好"` and `"问题"`; duplicate `"糟糕"` in `_ZH_NEG`; dead `if/else` in `compute_thread_stats`.
   - *Fix*: Restricted `_CAPITALIZED_PHRASE_RE` whitespace to `[ \t]+`; added `\u3040-\u30ff` (Hiragana/Katakana) to `_HASHTAG_RE`; removed bare `"好"` from `_ZH_POS`, deduplicated `_ZH_NEG`, and ignored neutralized `"问题"` (`没问题` / `解决...问题`).
   - *Verification*: `test_offline_analyzer_cjk_and_newline_entities` passes; live checks on `1894099637218545984`, `1687079667332001792`, and `1081544630754103296` confirm all three fixes.

5. **Atomic rate-limit buckets & LLM daily cap ordering** (`groklens/db.py`, `groklens/rate_limit.py`, `groklens/web.py`, `tests/test_api.py`)
   - *Evidence*: `web.py` called `check_and_consume_llm_daily_cap` *before* `thread_fetcher.fetch()`, burning daily LLM quota on `400`/`404`/`502` fetch failures; `rate_limit.py` checked then incremented in separate SQLite transactions.
   - *Fix*: Added atomic `Database.try_consume_bucket()`, validated non-empty input before IP limit, and moved `check_and_consume_llm_daily_cap` to run *after* `fetch()` / pasted-text parsing.
   - *Verification*: `test_failed_fetch_does_not_consume_llm_daily_cap` passes.

---

## Part C — Copy & De-AI-ification Summary

Rewrote human-facing copy in plain, concrete engineering prose matching Part A/B evidence across:
- `README.md` (updated badges to `Python 3.10+` and `16 passing`, documented Guest GraphQL 404 reality and syndication limits honestly, removed marketing language and Live Search overclaims, rewrote ZH overview naturally)
- `groklens/templates/base.html`, `groklens/templates/index.html`, `groklens/templates/report.html`, `groklens/templates/history.html`
- `groklens/static/app.js` (EN and ZH dictionaries kept in sync)
- `groklens/analyzer.py`, `groklens/models.py`, `groklens/cli.py`, `groklens/web.py`, `groklens/__init__.py`

Final test run after all edits:
- `/data/home/groklens/.venv/bin/python -m pytest -v` -> **16 passed, 2 warnings in 0.29s**
- Live `uvicorn` smoke test on `127.0.0.1:8915` -> `/healthz` 200, `/favicon.ico` 200 (`image/svg+xml`), `/` 200, `/api/analyze` (`karpathy/status/1894099637218545984`) 200 (`/r/5704bd0acf`, `source=syndication`, `quoted=True`, `tldr='Agency > Intelligence Are you hiring for agency?'`), `/r/5704bd0acf` 200, `/history` 200.
