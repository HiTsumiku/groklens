"""SQLite persistence layer for cached threads, intelligence reports, and rate limits."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from groklens.models import IntelligenceReport, ReportSummary, ThreadContext


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    """Lightweight SQLite store using stdlib sqlite3."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._persistent_conn: Optional[sqlite3.Connection] = None
        if db_path != ":memory:":
            Path(db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self.db_path == ":memory:":
            if self._persistent_conn is None:
                self._persistent_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._persistent_conn.row_factory = sqlite3.Row
            return self._persistent_conn
        conn = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _close_if_needed(self, conn: sqlite3.Connection) -> None:
        if self.db_path != ":memory:":
            conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                if self.db_path != ":memory:":
                    conn.execute("PRAGMA journal_mode=WAL;")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS thread_cache (
                        tweet_id TEXT PRIMARY KEY,
                        source TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        fetched_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS reports (
                        id TEXT PRIMARY KEY,
                        tweet_id TEXT,
                        source_url TEXT NOT NULL,
                        input_mode TEXT NOT NULL,
                        analysis_mode TEXT NOT NULL,
                        model TEXT NOT NULL,
                        author_handle TEXT NOT NULL,
                        author_name TEXT NOT NULL,
                        tldr TEXT NOT NULL,
                        sentiment_label TEXT NOT NULL,
                        post_count INTEGER NOT NULL,
                        report_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );

                    CREATE INDEX IF NOT EXISTS idx_reports_created_at
                        ON reports(created_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_reports_tweet_id
                        ON reports(tweet_id);

                    CREATE TABLE IF NOT EXISTS rate_limits (
                        bucket_key TEXT PRIMARY KEY,
                        count INTEGER NOT NULL,
                        expires_at INTEGER NOT NULL
                    );
                    """
                )
                conn.commit()
            finally:
                self._close_if_needed(conn)

    # ---- Thread Cache ----

    def get_cached_thread(self, tweet_id: str) -> Optional[ThreadContext]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT payload_json FROM thread_cache WHERE tweet_id = ?",
                    (tweet_id,),
                ).fetchone()
                if not row:
                    return None
                data = json.loads(row["payload_json"])
                ctx = ThreadContext.model_validate(data)
                ctx.cached = True
                return ctx
            finally:
                self._close_if_needed(conn)

    def save_cached_thread(self, thread: ThreadContext) -> None:
        payload = thread.model_copy(update={"cached": False}).model_dump_json()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO thread_cache (tweet_id, source, payload_json, fetched_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(tweet_id) DO UPDATE SET
                        source = excluded.source,
                        payload_json = excluded.payload_json,
                        fetched_at = excluded.fetched_at
                    """,
                    (thread.tweet_id, thread.source, payload, thread.fetched_at or _utc_now_iso()),
                )
                conn.commit()
            finally:
                self._close_if_needed(conn)

    # ---- Reports ----

    def save_report(self, report: IntelligenceReport) -> None:
        author_handle = "pasted"
        author_name = "Pasted Text"
        if report.thread and report.thread.focal_tweet:
            author_handle = report.thread.focal_tweet.author.screen_name or "unknown"
            author_name = report.thread.focal_tweet.author.name or author_handle

        payload = report.model_dump_json()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO reports (
                        id, tweet_id, source_url, input_mode, analysis_mode, model,
                        author_handle, author_name, tldr, sentiment_label,
                        post_count, report_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        report_json = excluded.report_json,
                        tldr = excluded.tldr,
                        sentiment_label = excluded.sentiment_label,
                        analysis_mode = excluded.analysis_mode,
                        model = excluded.model
                    """,
                    (
                        report.id,
                        report.tweet_id,
                        report.source_url,
                        report.input_mode,
                        report.analysis_mode,
                        report.model,
                        author_handle,
                        author_name,
                        report.tldr,
                        report.sentiment.label,
                        report.stats.post_count,
                        payload,
                        report.created_at,
                    ),
                )
                conn.commit()
            finally:
                self._close_if_needed(conn)

    def get_report(self, report_id: str) -> Optional[IntelligenceReport]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT report_json FROM reports WHERE id = ?",
                    (report_id,),
                ).fetchone()
                if not row:
                    return None
                return IntelligenceReport.model_validate_json(row["report_json"])
            finally:
                self._close_if_needed(conn)

    def list_reports(self, limit: int = 20, offset: int = 0) -> list[ReportSummary]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, source_url, tweet_id, input_mode, analysis_mode, model,
                           author_handle, author_name, tldr, sentiment_label,
                           post_count, created_at
                    FROM reports
                    ORDER BY created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (limit, offset),
                ).fetchall()
                return [ReportSummary(**dict(r)) for r in rows]
            finally:
                self._close_if_needed(conn)

    def count_reports(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM reports").fetchone()
                return int(row["cnt"]) if row else 0
            finally:
                self._close_if_needed(conn)

    # ---- Rate limiting & daily cap ----

    def try_consume_bucket(self, bucket_key: str, limit: int, ttl_seconds: int) -> tuple[bool, int]:
        """Atomically check and increment a rate-limit bucket inside one lock/transaction."""
        if limit <= 0:
            return False, 0
        now = int(time.time())
        expires_at = now + ttl_seconds
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM rate_limits WHERE expires_at < ?", (now,))
                row = conn.execute(
                    "SELECT count, expires_at FROM rate_limits WHERE bucket_key = ?",
                    (bucket_key,),
                ).fetchone()
                if row and int(row["expires_at"]) >= now:
                    current = int(row["count"])
                    if current >= limit:
                        conn.commit()
                        return False, current
                    new_count = current + 1
                    conn.execute(
                        "UPDATE rate_limits SET count = ? WHERE bucket_key = ?",
                        (new_count, bucket_key),
                    )
                else:
                    new_count = 1
                    conn.execute(
                        """
                        INSERT INTO rate_limits (bucket_key, count, expires_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(bucket_key) DO UPDATE SET
                            count = excluded.count,
                            expires_at = excluded.expires_at
                        """,
                        (bucket_key, new_count, expires_at),
                    )
                conn.commit()
                return True, new_count
            finally:
                self._close_if_needed(conn)

    def increment_bucket(self, bucket_key: str, ttl_seconds: int) -> int:
        now = int(time.time())
        expires_at = now + ttl_seconds
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM rate_limits WHERE expires_at < ?", (now,))
                row = conn.execute(
                    "SELECT count, expires_at FROM rate_limits WHERE bucket_key = ?",
                    (bucket_key,),
                ).fetchone()
                if row and int(row["expires_at"]) >= now:
                    new_count = int(row["count"]) + 1
                    conn.execute(
                        "UPDATE rate_limits SET count = ? WHERE bucket_key = ?",
                        (new_count, bucket_key),
                    )
                else:
                    new_count = 1
                    conn.execute(
                        """
                        INSERT INTO rate_limits (bucket_key, count, expires_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(bucket_key) DO UPDATE SET
                            count = excluded.count,
                            expires_at = excluded.expires_at
                        """,
                        (bucket_key, new_count, expires_at),
                    )
                conn.commit()
                return new_count
            finally:
                self._close_if_needed(conn)

    def get_bucket_count(self, bucket_key: str) -> int:
        now = int(time.time())
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT count, expires_at FROM rate_limits WHERE bucket_key = ?",
                    (bucket_key,),
                ).fetchone()
                if not row or int(row["expires_at"]) < now:
                    return 0
                return int(row["count"])
            finally:
                self._close_if_needed(conn)
