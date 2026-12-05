"""Command-line interface for GrokLens (`groklens <x-url>` and `python -m groklens`)."""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Optional

from groklens.analyzer import (
    AnalysisError,
    analyze_thread,
    build_thread_from_pasted_text,
)
from groklens.config import get_settings
from groklens.db import Database
from groklens.fetcher import XThreadFetcher
from groklens.formatters import report_to_markdown
from groklens.models import FetchError


async def _run_cli_async(args: argparse.Namespace) -> int:
    settings = get_settings()
    db = Database(settings.db_path)

    if args.text:
        thread = build_thread_from_pasted_text(args.text)
        input_mode = "text"
    else:
        fetcher = XThreadFetcher(db=db, timeout_seconds=settings.fetch_timeout_seconds)
        try:
            thread = await fetcher.fetch(args.target, use_cache=not args.no_cache)
        except FetchError as exc:
            print(f"Error [{exc.code.value}]: {exc.message}", file=sys.stderr)
            if exc.details:
                print(f"Details: {exc.details}", file=sys.stderr)
            return 1
        input_mode = "url"

    try:
        report = await analyze_thread(
            thread,
            settings,
            input_mode=input_mode,
            force_offline=args.offline,
        )
    except AnalysisError as exc:
        print(f"Analysis error: {exc.message}", file=sys.stderr)
        return 1

    db.save_report(report)

    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(report_to_markdown(report), end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="groklens",
        description="Fetch an X post (or read pasted text) and print a Markdown or JSON report.",
    )
    parser.add_argument(
        "target",
        nargs="?",
        help="X post URL or numeric tweet ID (e.g. https://x.com/jack/status/20)",
    )
    parser.add_argument(
        "--text",
        help="Analyze pasted text directly instead of fetching from X (separate posts with blank lines).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use the local extractive analyzer even when LLM_API_KEY is set.",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Skip the SQLite thread cache and fetch fresh from X.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print raw report JSON instead of Markdown.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.target and not args.text:
        parser.print_help(sys.stderr)
        return 2

    return asyncio.run(_run_cli_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
