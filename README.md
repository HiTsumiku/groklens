<p align="center">
  <img src="docs/banner.svg" alt="GrokLens — Turn any X post into an intelligence report" width="100%" />
</p>

<p align="center">
  <a href="https://lens.euno.cn"><img src="https://img.shields.io/badge/Live_Demo-lens.euno.cn-bc3f12?style=flat-square" alt="Live Demo" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-1a1611?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Python-3.11+-1a1611?style=flat-square" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/Tests-13_passing-2e6b34?style=flat-square" alt="13 tests passing" />
  <img src="https://img.shields.io/badge/Powered_by-Grok-1a1611?style=flat-square" alt="Powered by Grok" />
</p>

<p align="center">
  <a href="https://lens.euno.cn"><b>Live Demo</b></a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="#rest-api">REST API</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#中文说明-chinese-overview">中文说明</a> ·
  <a href="#roadmap">Roadmap</a>
</p>

**Turn any X (Twitter) post or thread into a structured intelligence report, powered by Grok.**

GrokLens is a lightweight, open-source web app, REST API, and CLI that reconstructs an X conversation (focal post, parent chain, quoted post, and author self-thread) without requiring an X account or X API key, and distills it into an intelligence brief with TL;DR, key points, notable claims with stance, EN/ZH sentiment, extracted entities, "why it matters", and suggested follow-up questions.

---

## Screenshots

<p align="center">
  <img src="https://lens.euno.cn/static/shots/home.png" alt="GrokLens home — request an analysis" width="100%" />
</p>

<p align="center">
  <img src="https://lens.euno.cn/static/shots/report.png" alt="GrokLens intelligence report" width="100%" />
</p>

---

## Why Grok?

X threads are dense, fast-moving, and often refer to events happening right now. Grok (`grok-4.7` via `https://api.x.ai/v1`) is uniquely positioned for X intelligence:

- **Native conversational comprehension:** Handles X vernacular, quote-post irony, reply chains, and multi-language (EN/中文) threads cleanly in strict JSON mode.
- **OpenAI-compatible & provider-abstracted:** Works out of the box with xAI's `https://api.x.ai/v1` endpoint, or any OpenAI-compatible provider via `LLM_BASE_URL`.
- **Live Search & real-time X context roadmap:** Designed to plug directly into xAI Live Search / real-time X grounding so future versions can verify claims against breaking replies, Community Notes, and cited primary sources automatically.
- **Zero-key Offline Demo Mode:** When `LLM_API_KEY` is empty, GrokLens falls back transparently to an engagement- and position-weighted extractive analyzer + EN/中文 lexicon sentiment engine (`"Offline demo mode — add a Grok API key for full AI analysis"`).

---

## Architecture

```mermaid
flowchart LR
    U[Web UI / CLI / REST Client] --> API[FastAPI + Jinja2 App]
    API --> RL[Per-IP & Daily LLM Limiter]
    API --> F[XThreadFetcher]
    F -->|1. Primary| GQL[X Guest GraphQL TweetDetail]
    F -->|2. Fallback| SYN[CDN Syndication API]
    F -->|3. On failure| PASTE[Paste-Text Fallback]
    F <--> DB[(SQLite: thread_cache + reports)]
    API --> A[Analysis Engine]
    A -->|LLM_API_KEY set| GROK[xAI Grok Chat Completions + 1x JSON Repair]
    A -->|No key / offline| OFF[Offline Extractive + EN/ZH Lexicon]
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
# Optionally edit .env and set LLM_API_KEY=xai-...

uvicorn groklens.web:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000` in your browser.

### 2. CLI Usage

```bash
# Analyze an X URL and print Markdown report to stdout
groklens https://x.com/jack/status/20

# Or via module invocation
python -m groklens https://x.com/jack/status/20

# Analyze pasted text directly or force offline mode
groklens --text "xAI shipped Grok 4.7 with faster JSON outputs." --offline
groklens https://x.com/jack/status/20 --json
```

### 3. Docker

```bash
cp .env.example .env
docker compose up -d --build
```

### 4. systemd + Caddy (1 GB VPS)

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

| Variable | Default | Description |
| --- | --- | --- |
| `LLM_BASE_URL` | `https://api.x.ai/v1` | OpenAI-compatible API base URL |
| `LLM_API_KEY` | *(empty)* | API key; empty activates Offline Demo Mode |
| `LLM_MODEL` | `grok-4.7` | Model ID sent to `/chat/completions` |
| `GROKLENS_DB_PATH` | `./data/groklens.db` | SQLite database file path |
| `ANALYZE_RATE_LIMIT_PER_HOUR` | `20` | Per-IP hourly limit for `POST /api/analyze` |
| `LLM_DAILY_CAP` | `200` | Global daily cap on external LLM requests |
| `HOST` | `0.0.0.0` | Server bind host |
| `PORT` | `8000` | Server bind port |
| `LOG_LEVEL` | `info` | Uvicorn log level |

---

## REST API

- `GET /healthz` — Health status, active mode/model, and stored report count.
- `POST /api/fetch` — Body: `{"url_or_id": "<x-url-or-id>", "use_cache": true}`. Returns reconstructed `ThreadContext` or typed error (`invalid_url`, `not_found`, `upstream_blocked`, `rate_limited`, `timeout`, `network_error`, `parse_error`).
- `POST /api/analyze` — Body: `{"url_or_id": "...", "pasted_text": "...", "use_cache": true, "force_offline": false}`. Stores report in SQLite and returns full `IntelligenceReport` with `permalink: "/r/<id>"`.
- `GET /api/reports?limit=20&offset=0` — Paginated list of recent report summaries.
- `GET /api/reports/{id}` — Full stored `IntelligenceReport` JSON.
- `GET /api/reports/{id}/markdown` — Markdown export of the report.

Web pages: `/` (home & analyzer), `/r/{id}` (report permalink), `/history` (paginated archive).

---

## Roadmap

- [ ] xAI **Live Search** grounding for claim verification against live X replies & web citations
- [ ] Multi-thread comparison & watchlist digests
- [ ] Export to PDF / Notion / Obsidian Markdown bundles
- [ ] Optional RSS / webhook notifications for tracked accounts

---

## 中文说明 (Chinese Overview)

**GrokLens** 是一个轻量级开源项目（Web 应用 + REST API + CLI），可将任意 X（Twitter）帖子或长串文自动转化为结构化情报简报。

- **免账号免 X API 抓取**：优先使用 X Guest Token + GraphQL `TweetDetail` 重构完整对话（父级回复链、目标主贴、引用贴、作者自回复串文），失败时自动回退到 `cdn.syndication.twimg.com`，若均被限制则提供“粘贴文本”降级模式，并将抓取结果缓存于 SQLite。
- **双模式分析引擎**：配置 `LLM_API_KEY` 后调用 xAI Grok（默认 `grok-4.7`）生成严格 JSON 报告（含一次自动校验修复）；未配置密钥时启用内置离线演示模式（基于互动度与位置的抽取式摘要 + 中英文情感词典 + 实体与统计）。
- **轻量部署**：Python 3 + FastAPI + SQLite + 原生 JS/CSS（无前端构建步骤），在 512 MB 内存限制下即可稳定运行，支持界面一键切换 **EN / 中文**。

---

## License

Released under the [MIT License](LICENSE).
