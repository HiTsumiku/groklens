<p align="center">
  <img src="docs/banner.svg" alt="GrokLens — Fetch X posts and turn them into readable reports" width="100%" />
</p>

<p align="center">
  <a href="https://demo.pid.loc.cc"><img src="https://img.shields.io/badge/Live_Demo-demo.pid.loc.cc-bc3f12?style=flat-square" alt="Live Demo" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-1a1611?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Python-3.10+-1a1611?style=flat-square" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Tests-16_passing-2e6b34?style=flat-square" alt="16 tests passing" />
  <img src="https://img.shields.io/badge/Grok_API-grok--4.7-1a1611?style=flat-square" alt="Grok API" />
</p>

<p align="center">
  <a href="https://demo.pid.loc.cc"><b>Live Demo</b></a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="#what-x-fetching-actually-gets-today">Fetching Limits</a> ·
  <a href="#rest-api">REST API</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#中文说明">中文说明</a>
</p>

**Fetch an X (Twitter) post without an X account, and turn it into a short Markdown or JSON report.**

GrokLens is a small FastAPI web app, REST API, and CLI backed by SQLite. Give it an X status URL, a numeric tweet ID, or pasted text, and it produces a report with a TL;DR, key points, claims with stance labels, EN/ZH sentiment, entities, "why it matters", and follow-up questions.

If `LLM_API_KEY` is set, it sends the fetched conversation to xAI's Grok (`grok-4.7` at `https://api.x.ai/v1`, or any OpenAI-compatible URL) and runs one repair retry if the JSON fails schema validation. If `LLM_API_KEY` is empty, it falls back to a local extractive summarizer and an EN/中文 word list so you can run or demo it with zero API cost.

---

## What X Fetching Actually Gets Today

No X account or X API key is required, which comes with real upstream limits:

1. **Guest GraphQL (`TweetDetail`) first, Syndication fallback second.** GrokLens first requests a guest token from `api.twitter.com` / `api.x.com` and queries `TweetDetail`. In practice, X rotates query IDs and currently returns `HTTP 404` to guest `TweetDetail` calls from server IPs, so live fetches fall back to `cdn.syndication.twimg.com/tweet-result`.
2. **What Syndication gives you:** the focal post, its quoted post (if any), likes and reply counts, and up to **9 parent replies** (1 embedded `parent` plus up to 8 upward hops along `in_reply_to_status_id_str`).
3. **What Syndication does NOT give you:**
   - **No downward author self-threads** when starting from a root tweet URL (you only get the root tweet; use a reply deeper in the thread to pull parents upward, or paste the thread manually).
   - **280-character cutoff on long Note Tweets** (`cdn.syndication.twimg.com` truncates long-form posts).
   - **No retweet, quote, or view counts** (those fields are absent from syndication JSON and show `0`).
4. **Paste Text mode:** When X blocks a request or you want a full multi-post thread analyzed, switch to Paste Text (or `--text` on the CLI) and separate posts with blank lines.

Fetched threads are cached in SQLite (`thread_cache`) so repeat requests don't re-hit X.

---

## Architecture

```mermaid
flowchart LR
    U[Web UI / CLI / REST] --> API[FastAPI + Jinja2]
    API --> RL[Per-IP & Daily LLM Cap]
    API --> F[XThreadFetcher]
    F -->|1. Try| GQL[X Guest GraphQL TweetDetail]
    F -->|2. Fallback| SYN[cdn.syndication.twimg.com + up to 8 parent hops]
    F <--> DB[(SQLite: thread_cache + reports)]
    API --> A[Analyzer]
    A -->|LLM_API_KEY set| GROK[OpenAI-compatible /chat/completions + 1x JSON repair]
    A -->|Empty key / --offline| OFF[Local extractive scorer + EN/ZH word list]
    A --> DB
```

---

## Quickstart

### 1. Local Python

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install --no-deps -e .

cp .env.example .env
# Optional: set LLM_API_KEY=xai-... in .env

uvicorn groklens.web:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000`.

### 2. CLI

```bash
# Fetch an X URL and print Markdown to stdout
groklens https://x.com/jack/status/20

# Or run as a module
python -m groklens https://x.com/jack/status/20

# Analyze pasted text directly, force offline mode, or print JSON
groklens --text "First post.\n\nSecond post in thread." --offline
groklens https://x.com/jack/status/20 --json
```

### 3. Docker

```bash
cp .env.example .env
docker compose up -d --build
```

### 4. systemd + Caddy (small VPS)

Measured memory footprint of `uvicorn --workers 1` is ~52 MB RSS at idle and ~58–63 MB RSS while serving `/api/analyze`, leaving plenty of headroom under the `MemoryMax=512M` cap in `deploy/groklens.service`.

```bash
sudo mkdir -p /opt/groklens/data
sudo cp -r . /opt/groklens/
sudo cp deploy/groklens.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now groklens
```

Append [deploy/Caddyfile.snippet](deploy/Caddyfile.snippet) to `/etc/caddy/Caddyfile` and reload Caddy.

---

## Configuration

| Variable | Default | What it controls |
| --- | --- | --- |
| `LLM_BASE_URL` | `https://api.x.ai/v1` | OpenAI-compatible API base URL |
| `LLM_API_KEY` | *(empty)* | API key; empty runs the local offline analyzer |
| `LLM_MODEL` | `grok-4.7` | Model ID sent to `/chat/completions` |
| `GROKLENS_DB_PATH` | `./data/groklens.db` | SQLite file path |
| `ANALYZE_RATE_LIMIT_PER_HOUR` | `20` | Per-IP hourly limit on `POST /api/analyze` |
| `LLM_DAILY_CAP` | `200` | Global daily cap on external LLM requests |
| `HOST` | `0.0.0.0` | Server bind host |
| `PORT` | `8000` | Server bind port |
| `LOG_LEVEL` | `info` | Uvicorn log level |

---

## REST API

- `GET /healthz` — Status, active mode/model, and saved report count.
- `POST /api/fetch` — Body: `{"url_or_id": "<x-url-or-id>", "use_cache": true}`. Returns `ThreadContext` JSON or a typed error (`invalid_url`, `not_found`, `upstream_blocked`, `rate_limited`, `timeout`, `network_error`, `parse_error`).
- `POST /api/analyze` — Body: `{"url_or_id": "...", "pasted_text": "...", "use_cache": true, "force_offline": false}`. Saves the report to SQLite and returns `IntelligenceReport` with `permalink: "/r/<id>"`.
- `GET /api/reports?limit=20&offset=0` — Paginated report summaries.
- `GET /api/reports/{id}` — Full stored `IntelligenceReport` JSON.
- `GET /api/reports/{id}/markdown` — Plain Markdown export.

Web routes: `/` (analyzer & recent reports), `/r/{id}` (report page), `/history` (paginated list).

---

## Roadmap (Not Yet Implemented)

- [ ] Optional xAI Live Search / web grounding when verifying claims in Grok mode
- [ ] Watchlist digests and multi-thread comparison
- [ ] Export bundles for Obsidian / Notion

---

## 中文说明

**GrokLens** 是一个基于 FastAPI + SQLite 的开源小工具（带 Web 页面、REST API 和 CLI），用来把 X（Twitter）帖子整理成一份好读的 Markdown / JSON 摘要。

- **抓取方式与真实限制**：不用登录 X，也不需要 X API Key。程序会先尝试 X 的 Guest GraphQL `TweetDetail`，不过目前在服务器上经常直接 404，所以实际大多会回退到 `cdn.syndication.twimg.com`。Syndication 能拿到主贴、引用贴、点赞/回复数，以及顺着 `in_reply_to_status_id` 往上追最多 9 条父级回复；但它会把超过 280 字的长文（Note Tweet）截断、不返回转发/浏览数，也拿不到主贴往下的作者自回复串文。如果要分析完整长串文，可以直接用「粘贴文本」模式（多条之间空一行）。抓到的结果会缓存在 SQLite 里。
- **两种分析模式**：填了 `LLM_API_KEY` 就调用 xAI Grok（默认 `grok-4.7`）按严格 JSON 格式生成报告，格式不对时自动重试修复一次；没填 Key 时走本地离线模式（按位置、长度和互动数做句子抽取 + 中英文词表情绪打分）。
- **轻量部署**：没有前端构建流程，只有 Python + FastAPI + 原生 JS/CSS + SQLite。实测单 worker 运行内存约 52–63 MB RSS，512 MB 内存限制下绰绰有余，页面支持 **EN / 中文** 一键切换。

---

## License

[MIT](LICENSE)
