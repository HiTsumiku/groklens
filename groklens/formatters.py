"""Formatting helpers for rendering GrokLens IntelligenceReports to Markdown."""

from __future__ import annotations

from groklens.models import IntelligenceReport


def report_to_markdown(report: IntelligenceReport) -> str:
    """Render an IntelligenceReport as clean, readable Markdown."""
    lines: list[str] = []
    title_target = report.source_url
    if report.thread and report.thread.focal_tweet.author.screen_name not in ("unknown", "pasted"):
        title_target = f"@{report.thread.focal_tweet.author.screen_name} ({report.source_url})"

    lines.append(f"# GrokLens Report — {title_target}")
    lines.append("")
    lines.append(f"> **{report.mode_notice}**  ")
    lines.append(
        f"> Report ID: `{report.id}` | Mode: `{report.analysis_mode}` | "
        f"Model: `{report.model}` | Created: `{report.created_at}`"
    )
    lines.append("")

    lines.append("## TL;DR")
    lines.append(report.tldr)
    lines.append("")

    if report.key_points:
        lines.append("## Key Points")
        for kp in report.key_points:
            lines.append(f"- {kp}")
        lines.append("")

    if report.notable_claims:
        lines.append("## Notable Claims & Stance")
        for c in report.notable_claims:
            hint = f" — *{c.evidence_hint}*" if c.evidence_hint else ""
            lines.append(f"- **[{c.stance.upper()}]** {c.claim}{hint}")
        lines.append("")

    lines.append("## Sentiment")
    lines.append(
        f"- **Label:** `{report.sentiment.label}` (score: `{report.sentiment.score:+.2f}`)"
    )
    if report.sentiment.rationale:
        lines.append(f"- **Rationale:** {report.sentiment.rationale}")
    lines.append("")

    lines.append("## Entities")
    lines.append(f"- **People:** {', '.join(report.entities.people) or 'None detected'}")
    lines.append(f"- **Organizations:** {', '.join(report.entities.orgs) or 'None detected'}")
    lines.append(f"- **Topics:** {', '.join(report.entities.topics) or 'None detected'}")
    lines.append("")

    if report.why_it_matters:
        lines.append("## Why It Matters")
        lines.append(report.why_it_matters)
        lines.append("")

    if report.follow_up_questions:
        lines.append("## Suggested Follow-Up Questions")
        for q in report.follow_up_questions:
            lines.append(f"- {q}")
        lines.append("")

    s = report.stats
    lines.append("## Thread Statistics")
    lines.append(
        f"- Posts: {s.post_count} (parents: {s.parent_count}, self-thread: {s.self_thread_count}, "
        f"quoted: {'yes' if s.has_quoted else 'no'})"
    )
    lines.append(
        f"- Engagement: {s.total_likes:,} likes, {s.total_retweets:,} reposts, "
        f"{s.total_replies:,} replies, {s.total_views:,} views"
    )
    lines.append(f"- Length: {s.word_count} words / {s.char_count} chars")
    if s.hashtags:
        lines.append(f"- Hashtags: {', '.join('#' + h for h in s.hashtags)}")
    if s.mentions:
        lines.append(f"- Mentions: {', '.join('@' + m for m in s.mentions)}")
    if s.links:
        lines.append(f"- Links: {', '.join(s.links)}")
    lines.append("")

    if report.thread:
        lines.append("## Reconstructed Conversation")
        if report.thread.parent_chain:
            lines.append("### Parent Chain")
            for p in report.thread.parent_chain:
                lines.append(f"- **@{p.author.screen_name}**: {p.text}")
        ft = report.thread.focal_tweet
        lines.append("### Focal Post")
        lines.append(f"- **@{ft.author.screen_name}** ({ft.author.name}): {ft.text}")
        if report.thread.quoted_tweet:
            qt = report.thread.quoted_tweet
            lines.append("### Quoted Post")
            lines.append(f"- **@{qt.author.screen_name}**: {qt.text}")
        if report.thread.self_thread:
            lines.append("### Author Self-Thread")
            for idx, st in enumerate(report.thread.self_thread, start=1):
                lines.append(f"{idx}. **@{st.author.screen_name}**: {st.text}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
