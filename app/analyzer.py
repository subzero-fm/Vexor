from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from urllib.parse import urlparse

STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "if", "then", "so", "of", "to", "in",
    "on", "for", "with", "at", "by", "from", "as", "is", "are", "was", "were",
    "be", "been", "being", "it", "this", "that", "these", "those", "i", "you",
    "he", "she", "we", "they", "me", "my", "your", "our", "their", "not", "no",
    "yes", "just", "like", "about", "can", "will", "would", "could", "should",
    "have", "has", "had", "do", "does", "did", "what", "which", "who", "when",
    "where", "why", "how", "all", "any", "more", "most", "some", "than", "too",
    "very", "also", "into", "out", "up", "over", "after", "before", "because",
    "im", "dont", "its", "thats", "youre", "ive", "ill", "cant", "wont", "reddit",
    "http", "https", "www", "com", "deleted", "removed",
}

WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9'_-]{2,}")


def _utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def _words(text: str) -> list[str]:
    return [w.lower() for w in WORD_RE.findall(text) if w.lower() not in STOPWORDS]


def _domain(url: str) -> str | None:
    if not url:
        return None
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or host.endswith("reddit.com") or host.endswith("redd.it"):
        return None
    return host


TOP_INTERACTIONS = 15


def _removal_stats(comments: list[dict], submissions: list[dict]) -> dict:
    """Counts and share of user-deleted vs moderator-removed items."""
    total = len(comments) + len(submissions)
    out: dict = {"total_items": total}
    for status in ("deleted_by_user", "removed_by_mod"):
        nc = sum(1 for c in comments if c.get("removal_status") == status)
        ns = sum(1 for s in submissions if s.get("removal_status") == status)
        out[status] = {
            "comments": nc,
            "submissions": ns,
            "total": nc + ns,
            "pct": round(100 * (nc + ns) / total, 1) if total else 0.0,
        }
    return out


def _interactions(raw: dict, sampled_subs: list[dict]) -> dict:
    """Top reply partners, and all-time subreddits marked by sample overlap."""
    data = raw.get("interactions") or {}
    in_sample = {s["name"].lower() for s in sampled_subs}
    subs = [
        {**row, "in_sample": row["name"].lower() in in_sample}
        for row in (data.get("subreddits") or [])
    ]
    return {
        "users": (data.get("users") or [])[:TOP_INTERACTIONS],
        "subreddits": subs[:TOP_INTERACTIONS],
        "subreddits_total": len(subs),
        "overlap_count": sum(1 for row in subs if row["in_sample"]),
    }


def analyze(raw: dict) -> dict:
    comments = raw.get("comments") or []
    submissions = raw.get("submissions") or []
    created = float(raw.get("created_utc") or 0)
    now = datetime.now(timezone.utc)
    # None = unknown (archive data has no account creation date), not "0 days old".
    age_days = max(0, int((now.timestamp() - created) / 86400)) if created else None
    earliest = float(raw.get("earliest_item_utc") or 0)

    sub_counts: dict[str, dict[str, int | float]] = defaultdict(
        lambda: {"comments": 0, "submissions": 0, "score": 0}
    )
    hours = [0] * 24
    weekdays = [0] * 7
    word_counter: Counter[str] = Counter()
    domains: Counter[str] = Counter()
    nsfw_posts = 0
    timestamps: list[float] = []

    for item in comments:
        sub = item.get("subreddit") or "unknown"
        sub_counts[sub]["comments"] += 1
        sub_counts[sub]["score"] += item.get("score") or 0
        ts = float(item.get("created_utc") or 0)
        if ts:
            dt = _utc(ts)
            hours[dt.hour] += 1
            weekdays[dt.weekday()] += 1
            timestamps.append(ts)
        word_counter.update(_words(item.get("body") or ""))

    for item in submissions:
        sub = item.get("subreddit") or "unknown"
        sub_counts[sub]["submissions"] += 1
        sub_counts[sub]["score"] += item.get("score") or 0
        ts = float(item.get("created_utc") or 0)
        if ts:
            dt = _utc(ts)
            hours[dt.hour] += 1
            weekdays[dt.weekday()] += 1
            timestamps.append(ts)
        if item.get("over_18"):
            nsfw_posts += 1
        word_counter.update(_words((item.get("title") or "") + " " + (item.get("selftext") or "")))
        domain = _domain(item.get("url") or "")
        if domain:
            domains[domain] += 1

    ranked_subs = sorted(
        (
            {
                "name": name,
                "comments": int(vals["comments"]),
                "submissions": int(vals["submissions"]),
                "items": int(vals["comments"]) + int(vals["submissions"]),
                "score": int(vals["score"]),
            }
            for name, vals in sub_counts.items()
        ),
        key=lambda row: row["items"],
        reverse=True,
    )

    comment_scores = [int(c.get("score") or 0) for c in comments]
    submission_scores = [int(s.get("score") or 0) for s in submissions]

    sample_comments = sorted(comments, key=lambda c: int(c.get("score") or 0), reverse=True)[:8]
    sample_posts = sorted(submissions, key=lambda s: int(s.get("score") or 0), reverse=True)[:8]

    span_days = 0
    if timestamps:
        span_days = max(1, int((max(timestamps) - min(timestamps)) / 86400))

    items = len(comments) + len(submissions)
    cadence = round(items / span_days, 2) if span_days else 0

    return {
        "username": raw.get("username"),
        "id": raw.get("id"),
        "icon_img": raw.get("icon_img"),
        "created_utc": created or None,
        "created_iso": _utc(created).isoformat() if created else None,
        "earliest_item_iso": _utc(earliest).isoformat() if earliest else None,
        "account_age_days": age_days,
        "comment_karma": raw.get("comment_karma"),
        "link_karma": raw.get("link_karma"),
        "total_karma": raw.get("total_karma"),
        "sampled_score": sum(comment_scores) + sum(submission_scores),
        "sources": raw.get("sources") or [],
        "pages": raw.get("pages"),
        "removal": _removal_stats(comments, submissions),
        "interactions": _interactions(raw, ranked_subs),
        "arctic_down": bool(raw.get("arctic_down")),
        "is_mod": raw.get("is_mod", False),
        "is_gold": raw.get("is_gold", False),
        "has_verified_email": raw.get("has_verified_email", False),
        "verified": raw.get("verified", False),
        "fetched_comments": len(comments),
        "fetched_submissions": len(submissions),
        "activity_span_days": span_days,
        "posts_per_day": cadence,
        "avg_comment_score": round(sum(comment_scores) / len(comment_scores), 2) if comment_scores else 0,
        "avg_submission_score": round(sum(submission_scores) / len(submission_scores), 2) if submission_scores else 0,
        "nsfw_submissions": nsfw_posts,
        "subreddits": ranked_subs[:25],
        "subreddit_count": len(ranked_subs),
        "hourly_utc": hours,
        "weekday_utc": weekdays,
        "top_words": [{"word": w, "count": n} for w, n in word_counter.most_common(30)],
        "top_domains": [{"domain": d, "count": n} for d, n in domains.most_common(12)],
        "top_comments": [
            {
                "subreddit": c.get("subreddit"),
                "body": (c.get("body") or "")[:500],
                "score": c.get("score"),
                "permalink": c.get("permalink"),
                "created_utc": c.get("created_utc"),
                "removal_status": c.get("removal_status") or "active",
            }
            for c in sample_comments
            if (c.get("body") or "") not in {"[deleted]", "[removed]"}
        ],
        "top_submissions": [
            {
                "subreddit": s.get("subreddit"),
                "title": s.get("title"),
                "score": s.get("score"),
                "permalink": s.get("permalink"),
                "created_utc": s.get("created_utc"),
                "removal_status": s.get("removal_status") or "active",
            }
            for s in sample_posts
        ],
        "llm_excerpt": _excerpt_for_llm(raw, ranked_subs),
    }


def _or_unknown(value) -> str:
    return "unknown" if value is None else str(value)


def _excerpt_for_llm(raw: dict, ranked_subs: list[dict]) -> str:
    lines = [
        f"Username: u/{raw.get('username')}",
        f"Account created unix: {raw.get('created_utc') or 'unknown'}",
        f"Comment karma: {_or_unknown(raw.get('comment_karma'))} Link karma: {_or_unknown(raw.get('link_karma'))}",
        "Top subreddits: "
        + ", ".join(f"{s['name']} ({s['items']})" for s in ranked_subs[:12]),
        "Recent comments:",
    ]
    for c in (raw.get("comments") or [])[:40]:
        body = (c.get("body") or "").replace("\n", " ")[:280]
        lines.append(f"- r/{c.get('subreddit')} [{c.get('score')}]: {body}")
    lines.append("Recent submissions:")
    for s in (raw.get("submissions") or [])[:25]:
        title = (s.get("title") or "")[:180]
        lines.append(f"- r/{s.get('subreddit')} [{s.get('score')}]: {title}")
    return "\n".join(lines)
