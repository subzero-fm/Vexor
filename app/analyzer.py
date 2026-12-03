from __future__ import annotations

import math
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
CONTROVERSIAL_LIMIT = 10
DORMANCY_DAYS = 60
SHIFT_MIN_WINDOW = 10        # items per window when looking for subreddit shifts
SHIFT_MAX_WINDOWS = 8
SHIFT_PRIOR_SHARE = 0.15     # new primary sub had < 15% of the previous window
EXCERPT_CHARS = 300
OPINION_LIMIT = 15
OPINION_MIN_CHARS = 200
OPINION_EXCERPT_CHARS = 600

# Normative / argumentative markers. Selection is by how much an item argues,
# not by score, so the summary sees positions the author actually defends.
OPINION_MARKERS = {
    "should": r"\bshould(?:n'?t)?\b",
    "believe": r"\bbelieve\b",
    "unpopular opinion": r"\bunpopular opinion\b",
    "disagree": r"\bdisagree\b",
    "problem with": r"\bproblem with\b",
    "truth is": r"\btruth is\b",
    "people don't realize": r"\bpeople (?:don'?t|do not) realize\b",
    "overrated": r"\boverrated\b",
    "underrated": r"\bunderrated\b",
    "morally": r"\bmorally\b",
    "politically": r"\bpolitically\b",
    "philosophy": r"\bphilosoph(?:y|ical)\b",
    "society": r"\bsociety\b",
    "ideology": r"\bideolog(?:y|ies|ical)\b",
}
_OPINION_RES = {name: re.compile(rx, re.IGNORECASE) for name, rx in OPINION_MARKERS.items()}

MATRIX_SUBS = 5
ERA_MIN_ITEMS = 15
ERA_NAMES = ("early", "mid", "recent")
ERA_OPINIONS = 4
ERA_OPINION_CHARS = 400
DIGEST_ITEM_CHARS = 500
_USER_MENTION_RE = re.compile(r"(?<![\w/])/?u/[A-Za-z0-9_-]{3,20}\b")

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_SENTENCE_END_RE = re.compile(r"[.!?]+")


def _iso(ts: float | None) -> str | None:
    return _utc(ts).isoformat() if ts else None


def _public_items(comments: list[dict], submissions: list[dict]) -> list[dict]:
    """Still-public items as uniform records. Deleted/removed items are left out
    so nothing the author (or a moderator) took down is resurfaced."""
    out = []
    for c in comments:
        if (c.get("removal_status") or "active") != "active":
            continue
        out.append({"kind": "comment", "text": c.get("body") or "", **_meta(c)})
    for s in submissions:
        if (s.get("removal_status") or "active") != "active":
            continue
        text = " — ".join(t for t in (s.get("title"), s.get("selftext")) if t)
        out.append({"kind": "post", "text": text, **_meta(s)})
    return [i for i in out if i["text"].strip() and i["text"] not in {"[deleted]", "[removed]"}]


def _meta(item: dict) -> dict:
    return {
        "subreddit": item.get("subreddit") or "unknown",
        "score": int(item.get("score") or 0),
        "permalink": item.get("permalink"),
        "created_utc": float(item.get("created_utc") or 0),
    }


def _excerpt(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= EXCERPT_CHARS else text[:EXCERPT_CHARS].rstrip() + "…"


def _controversial(public: list[dict]) -> list[dict]:
    """Lowest-scoring public items: where the account draws pushback."""
    ranked = sorted(public, key=lambda i: (i["score"], -i["created_utc"]))[:CONTROVERSIAL_LIMIT]
    return [{**{k: i[k] for k in ("kind", "subreddit", "score", "permalink", "created_utc")},
             "text": _excerpt(i["text"])} for i in ranked]


def _sample_key(item: dict) -> str:
    return item.get("permalink") or f"{item.get('subreddit')}|{(item.get('text') or item.get('body') or '')[:80]}"


def _opinion_samples(
    public: list[dict],
    exclude: set[str],
    limit: int = OPINION_LIMIT,
    chars: int = OPINION_EXCERPT_CHARS,
) -> list[dict]:
    """Argument-dense public items, ranked by long-form first, then distinct
    value markers (+1 for quoting someone to rebut), then length. Items already
    shown as top- or lowest-scoring are skipped for a broader cross-section."""
    ranked = []
    for item in public:
        if _sample_key(item) in exclude:
            continue
        text = item["text"]
        markers = [name for name, rx in _OPINION_RES.items() if rx.search(text)]
        rebuttal = _has_rebuttal(text)
        signal = len(markers) + (1 if rebuttal else 0)
        if not signal:
            continue
        long_form = len(text) > OPINION_MIN_CHARS
        ranked.append(((long_form, signal, len(text)), item, markers, rebuttal))
    ranked.sort(key=lambda r: r[0], reverse=True)

    out = []
    for _, item, markers, rebuttal in ranked[:limit]:
        text = " ".join(item["text"].split())
        if len(text) > chars:
            text = text[:chars].rstrip() + "…"
        out.append({
            "kind": item["kind"],
            "subreddit": item["subreddit"],
            "score": item["score"],
            "permalink": item["permalink"],
            "created_utc": item["created_utc"],
            "markers": markers,
            "quoted_rebuttal": rebuttal,
            "text": text,
        })
    return out


def _dormancy_gaps(timestamps: list[float]) -> list[dict]:
    stamps = sorted(t for t in timestamps if t)
    gaps = []
    for a, b in zip(stamps, stamps[1:]):
        days = (b - a) / 86400
        if days > DORMANCY_DAYS:
            gaps.append({"start_iso": _iso(a), "end_iso": _iso(b), "days": int(days)})
    return sorted(gaps, key=lambda g: g["days"], reverse=True)


def _subreddit_shifts(items: list[tuple[float, str]]) -> list[dict]:
    """Split the timeline into equal-count windows and flag windows whose
    primary subreddit was nearly absent from the window before."""
    timeline = sorted((t, s) for t, s in items if t)
    if len(timeline) < 2 * SHIFT_MIN_WINDOW:
        return []
    size = max(SHIFT_MIN_WINDOW, -(-len(timeline) // SHIFT_MAX_WINDOWS))
    windows = [timeline[i:i + size] for i in range(0, len(timeline), size)]
    if len(windows) > 1 and len(windows[-1]) < size // 2:
        windows[-2].extend(windows.pop())

    shifts = []
    for prev, cur in zip(windows, windows[1:]):
        prev_counts = Counter(s for _, s in prev)
        cur_counts = Counter(s for _, s in cur)
        old, _ = prev_counts.most_common(1)[0]
        new, new_n = cur_counts.most_common(1)[0]
        prior_share = prev_counts.get(new, 0) / len(prev)
        if new != old and prior_share < SHIFT_PRIOR_SHARE:
            shifts.append({
                "from": old,
                "to": new,
                "at_iso": _iso(cur[0][0]),
                "from_share": round(prev_counts[old] / len(prev), 2),
                "to_share": round(new_n / len(cur), 2),
            })
    return shifts


def _behavioral_anomalies(comments: list[dict], submissions: list[dict]) -> dict:
    items = [(float(i.get("created_utc") or 0), i.get("subreddit") or "unknown") for i in (*comments, *submissions)]
    gaps = _dormancy_gaps([t for t, _ in items])
    return {
        "dormancy_gaps": gaps[:10],
        "dormancy_threshold_days": DORMANCY_DAYS,
        "longest_gap_days": gaps[0]["days"] if gaps else 0,
        "subreddit_shifts": _subreddit_shifts(items),
    }


def _own_words(text: str) -> str:
    """Drop quoted lines (> ...), URLs and u/ mentions so style reflects the
    author's voice and phrase stats never carry other people's usernames."""
    kept = [ln for ln in text.splitlines() if not ln.lstrip().startswith(">")]
    return _USER_MENTION_RE.sub(" ", _URL_RE.sub(" ", "\n".join(kept)))


def redact_mentions(text: str) -> str:
    return _USER_MENTION_RE.sub("u/[user]", text or "")


def _ngrams(tokens: list[str], n: int) -> set[str]:
    """Distinct n-grams ending on a content word: keeps "i think" and
    "to be fair", drops filler like "of the". A set, so callers count each
    phrase once per item and one repetitive comment can't dominate."""
    return {
        " ".join(tokens[i:i + n])
        for i in range(len(tokens) - n + 1)
        if tokens[i + n - 1] not in STOPWORDS
    }


def _own_tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(_own_words(text).lower())


def _has_rebuttal(text: str) -> bool:
    return any(ln.lstrip().startswith(">") for ln in text.splitlines())


def _has_marker(text: str) -> bool:
    return any(rx.search(text) for rx in _OPINION_RES.values())


def _avg(values: list[float], places: int = 1) -> float:
    return round(sum(values) / len(values), places) if values else 0.0


def _top_phrases(token_lists: list[list[str]], k: int = 3) -> list[dict]:
    counter: Counter = Counter()
    for tokens in token_lists:
        counter.update(_ngrams(tokens, 2) | _ngrams(tokens, 3))
    # Most frequent first; on ties prefer the longer, more specific phrase.
    ranked = sorted(counter.items(), key=lambda kv: (-kv[1], -len(kv[0].split()), kv[0]))
    return [{"phrase": g, "count": c} for g, c in ranked if c >= 2][:k]


def _subreddit_matrix(public: list[dict]) -> list[dict]:
    """How tone and argument habits differ across the top public communities."""
    by_sub: dict[str, list[dict]] = defaultdict(list)
    for item in public:
        by_sub[item["subreddit"]].append(item)
    top = sorted(by_sub.items(), key=lambda kv: (-len(kv[1]), kv[0].lower()))[:MATRIX_SUBS]

    rows = []
    for name, items in top:
        tokens = [_own_tokens(i["text"]) for i in items]
        n = len(items)
        rows.append({
            "subreddit": name,
            "items": n,
            "avg_score": _avg([i["score"] for i in items]),
            "avg_words": _avg([len(t) for t in tokens]),
            "argument_marker_rate": round(sum(_has_marker(i["text"]) for i in items) / n, 3),
            "quote_rebuttal_rate": round(sum(_has_rebuttal(i["text"]) for i in items) / n, 3),
            "top_phrases": _top_phrases(tokens),
        })
    return rows


def _day(ts: float) -> str:
    return _utc(ts).date().isoformat()


def _chronological_eras(public: list[dict]) -> list[dict]:
    """Early / mid / recent thirds of the public timeline (needs 15+ dated items)."""
    timeline = sorted((i for i in public if i["created_utc"]), key=lambda i: i["created_utc"])
    n = len(timeline)
    if n < ERA_MIN_ITEMS:
        return []
    bounds = [round(k * n / 3) for k in range(4)]
    eras = []
    for k, name in enumerate(ERA_NAMES):
        items = timeline[bounds[k]:bounds[k + 1]]
        start, end = items[0]["created_utc"], items[-1]["created_utc"]
        span_days = max(1.0, (end - start) / 86400)
        subs = Counter(i["subreddit"] for i in items).most_common(3)
        eras.append({
            "era": name,
            "start_date": _day(start),
            "end_date": _day(end),
            "items": len(items),
            "items_per_day": round(len(items) / span_days, 2),
            "avg_score": _avg([i["score"] for i in items]),
            "avg_words": _avg([len(_own_tokens(i["text"])) for i in items]),
            "top_subreddits": [{"name": s, "items": c} for s, c in subs],
            "opinion_samples": _opinion_samples(items, set(), limit=ERA_OPINIONS, chars=ERA_OPINION_CHARS),
        })
    return eras


def digest_items(raw: dict) -> list[dict]:
    """Every public item, oldest first, for the full-archive digest pass.

    Same exclusions as the summary packet: no deleted/removed text, no
    timestamps finer than a date (no hour-of-day), and other users' u/
    mentions redacted. Never sent to the browser."""
    public = _public_items(raw.get("comments") or [], raw.get("submissions") or [])
    out = []
    for item in sorted(public, key=lambda i: i["created_utc"]):
        text = redact_mentions(" ".join(item["text"].split()))
        if len(text) > DIGEST_ITEM_CHARS:
            text = text[:DIGEST_ITEM_CHARS].rstrip() + "…"
        out.append({
            "date": _day(item["created_utc"]) if item["created_utc"] else None,
            "subreddit": item["subreddit"],
            "kind": item["kind"],
            "score": item["score"],
            "text": text,
        })
    return out


def _stylometry(public: list[dict]) -> dict:
    """Recurring phrases and tone markers from the author's own public text."""
    grams: dict[int, Counter] = {2: Counter(), 3: Counter()}
    sentences = questions = exclaims = words = caps = quoted = 0

    for item in public:
        if _has_rebuttal(item["text"]):
            quoted += 1
        text = _own_words(item["text"])
        tokens = _TOKEN_RE.findall(text.lower())
        words += len(tokens)
        caps += sum(1 for w in re.findall(r"\b[A-Z]{3,}\b", text) if not w.isdigit())
        ends = _SENTENCE_END_RE.findall(text)
        sentences += max(1, len(ends)) if tokens else 0
        questions += sum(1 for e in ends if "?" in e)
        exclaims += sum(1 for e in ends if "!" in e)
        for n, counter in grams.items():
            counter.update(_ngrams(tokens, n))

    def top(counter: Counter, k: int) -> list[dict]:
        return [{"phrase": g, "count": c} for g, c in counter.most_common() if c >= 2][:k]

    n_items = len(public)
    return {
        "items_analyzed": n_items,
        "top_bigrams": top(grams[2], 10),
        "top_trigrams": top(grams[3], 10),
        "question_ratio": round(questions / sentences, 3) if sentences else 0.0,
        "exclamation_ratio": round(exclaims / sentences, 3) if sentences else 0.0,
        "avg_words_per_item": round(words / n_items, 1) if n_items else 0.0,
        "caps_words_per_100": round(100 * caps / words, 2) if words else 0.0,
        "quote_reply_ratio": round(quoted / n_items, 3) if n_items else 0.0,
    }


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


# ─── automation / bot-likelihood signals ─────────────────────────────────────
# Heuristics, not proof: each signal has an innocent explanation on its own
# (a copy-paste FAQ answer, a night-shift worker, a power user). The score only
# says how many independent layers point the same way, and every point it
# awards is itemised in "components" so the number stays auditable.

# Subreddits where literal HTML, entities and templating are normal content.
CODE_SUBS = {
    "programming", "learnprogramming", "askprogramming", "coding", "codinghelp",
    "python", "learnpython", "django", "flask", "javascript", "learnjavascript",
    "typescript", "node", "reactjs", "vuejs", "angular", "webdev", "web_design",
    "frontend", "html", "css", "php", "java", "csharp", "cpp", "golang", "rust",
    "ruby", "rails", "swift", "kotlin", "sysadmin", "devops", "bash", "linux",
    "commandline", "selfhosted", "homelab", "regex", "json", "chatgptcoding",
}
_CODE_BLOCK_RE = re.compile(r"(?s:```.*?```)|`[^`\n]+`|^(?: {4}|\t)[^\n]*$", re.MULTILINE)
_HTML_TAG_RE = re.compile(r"<\s*(?:p|br|div|span)\b[^>]*>|<\s*/\s*(?:p|div|span)\s*>|<a\s+href", re.IGNORECASE)
# Reddit stores & < > once-escaped, so a single "&amp;" is normal; these are not.
_ENTITY_RE = re.compile(r"&amp;(?:amp|lt|gt|quot|#\d+);|&nbsp;|&quot;|&#0?39;|&#x27;", re.IGNORECASE)
_LLM_ARTIFACT_RE = re.compile(
    r"\bas an ai\b|\bas a large language model\b|certainly! here|\bi cannot fulfill\b"
    r"|\bregenerate response\b|\{\s*\"comment\"\s*:|\{\{",
    re.IGNORECASE,
)
SLOP_PHRASES = (
    "it's important to note", "it is important to note", "delve into", "delves into",
    "in conclusion", "it's crucial to", "it is crucial to", "on the other hand, it's crucial",
    "a testament to", "navigate the complexities", "rich tapestry", "in today's fast-paced",
    "ever-evolving landscape", "i hope this helps", "let's dive in",
)
_SLOP_RE = re.compile("|".join(re.escape(p) for p in SLOP_PHRASES), re.IGNORECASE)
_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S", re.MULTILINE)

DUP_MIN_TOKENS = 5           # "thanks!" twice is not a script
DUP_JACCARD = 0.85
DUP_MAX_ITEMS = 800          # newest items compared pairwise (bounded cost)
CIRCADIAN_MIN_ITEMS = 48
CADENCE_MIN_GAPS = 20
BURST_ITEMS_PER_DAY = 50
DEPTH_MIN_COMMENTS = 20
TIER_MODERATE = 25
TIER_ELEVATED = 55
CLEAN_FLAG = "Organic human variance and multi-turn engagement observed"


def _strip_code(text: str) -> str:
    return _CODE_BLOCK_RE.sub(" ", text)


def _markup_leaks(public: list[dict]) -> dict:
    counts = {"html_tags": 0, "entities": 0, "llm_artifacts": 0}
    items = 0
    for i in public:
        if i["subreddit"].lower() in CODE_SUBS:
            continue
        text = _strip_code(i["text"])
        found = {
            "html_tags": len(_HTML_TAG_RE.findall(text)),
            "entities": len(_ENTITY_RE.findall(text)),
            "llm_artifacts": len(_LLM_ARTIFACT_RE.findall(text)),
        }
        if any(found.values()):
            items += 1
            for k, v in found.items():
                counts[k] += v
    return {"items": items, "hits": sum(counts.values()), **counts}


def _duplicates(public: list[dict]) -> dict:
    newest = sorted(public, key=lambda i: i["created_utc"], reverse=True)[:DUP_MAX_ITEMS]
    token_sets = []
    for i in newest:
        toks = _TOKEN_RE.findall(_own_words(i["text"]).lower())
        if len(toks) >= DUP_MIN_TOKENS:
            token_sets.append(frozenset(toks))
    n = len(token_sets)
    copies = Counter(token_sets)                 # exact repeats collapse here
    uniques = list(copies)
    dup = [copies[u] > 1 for u in uniques]
    # Near-duplicates among distinct texts, via prefix filtering: with tokens in
    # one global rarest-first order, two sets with Jaccard >= t must share a
    # token within each one's first |x| - ceil(t*|x|) + 1 tokens. An inverted
    # index over those prefixes yields the only pairs worth comparing.
    freq = Counter(tok for u in uniques for tok in u)
    index: dict[str, list[int]] = defaultdict(list)
    near = 0
    for k, u in enumerate(uniques):
        toks = sorted(u, key=lambda t: (freq[t], t))
        cands: set[int] = set()
        for tok in toks[: len(toks) - math.ceil(DUP_JACCARD * len(toks)) + 1]:
            cands.update(index[tok])
            index[tok].append(k)
        for j in cands:
            o = uniques[j]
            if len(u & o) / len(u | o) > DUP_JACCARD:
                near += 1
                dup[k] = dup[j] = True
    exact = n - len(uniques)
    flagged = sum(copies[u] for u, d in zip(uniques, dup) if d)
    return {
        "eligible": n,
        "exact_repeats": exact,
        "near_pairs": near,
        "duplicated_items": flagged,
        "ratio_pct": round(100 * flagged / n, 1) if n else 0.0,
    }


def _circadian(timestamps: list[float]) -> dict:
    hours = [0] * 24
    for ts in timestamps:
        hours[_utc(ts).hour] += 1
    total = len(timestamps)
    if total < CIRCADIAN_MIN_ITEMS:
        return {"items": total, "quiet_window_share_pct": None, "quiet_window_start_utc": None,
                "active_hours": sum(1 for h in hours if h)}
    window = [sum(hours[(s + k) % 24] for k in range(6)) for s in range(24)]
    start = min(range(24), key=lambda s: window[s])
    return {
        "items": total,
        # Uniform round-the-clock activity puts 25% in any 6h window; a human
        # sleep dip usually leaves well under 10% there.
        "quiet_window_share_pct": round(100 * window[start] / total, 1),
        "quiet_window_start_utc": start,
        "active_hours": sum(1 for h in hours if h),
    }


def _cadence(timestamps: list[float]) -> dict:
    ts = sorted(timestamps)
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    per_day = Counter(_utc(t).date().isoformat() for t in ts)
    peak_day, peak = per_day.most_common(1)[0] if per_day else (None, 0)
    out = {
        "gaps": len(gaps),
        "interval_cv": None,
        "median_gap_minutes": None,
        "peak_day": peak_day,
        "peak_day_items": peak,
        "burst_days": sum(1 for v in per_day.values() if v > BURST_ITEMS_PER_DAY),
    }
    if len(gaps) >= CADENCE_MIN_GAPS:
        mean = sum(gaps) / len(gaps)
        if mean > 0:
            sd = (sum((g - mean) ** 2 for g in gaps) / len(gaps)) ** 0.5
            out["interval_cv"] = round(sd / mean, 2)
        out["median_gap_minutes"] = round(sorted(gaps)[len(gaps) // 2] / 60, 1)
    return out


def _thread_depth(comments: list[dict], submissions: list[dict]) -> dict:
    parents = [str(c.get("parent_id") or "") for c in comments]
    deep = sum(1 for p in parents if p.startswith("t1_"))
    top = sum(1 for p in parents if p.startswith("t3_"))
    known = deep + top
    engaged = deep + len(submissions)
    return {
        "top_level_comments": top,
        "deep_replies": deep,
        "submissions": len(submissions),
        # Share of activity that opens a thread or continues a conversation,
        # versus drive-by top-level replies. None when the archive lacks parent ids.
        "engagement_ratio": round(engaged / (engaged + top), 2) if known >= DEPTH_MIN_COMMENTS else None,
    }


def _slop_and_links(public: list[dict]) -> dict:
    words = slop_hits = slop_items = listicles = link_only = n_comments = 0
    for i in public:
        text = i["text"]
        words += len(text.split())
        hits = len(_SLOP_RE.findall(text))
        slop_hits += hits
        slop_items += bool(hits)
        if i["kind"] != "comment":
            continue
        n_comments += 1
        casual = i["subreddit"].lower() not in CODE_SUBS
        if casual and len(_BULLET_LINE_RE.findall(text)) >= 3:
            listicles += 1
        if _URL_RE.search(text) and len(_URL_RE.sub(" ", text).split()) < 4:
            link_only += 1
    n = len(public)
    return {
        "slop_phrase_hits": slop_hits,
        "slop_per_1k_words": round(1000 * slop_hits / words, 2) if words else 0.0,
        "slop_items_pct": round(100 * slop_items / n, 1) if n else 0.0,
        "listicle_comments": listicles,
        "link_only_comments": link_only,
        "link_only_pct": round(100 * link_only / n_comments, 1) if n_comments else 0.0,
    }


def _automation_signals(comments: list[dict], submissions: list[dict], public: list[dict]) -> dict:
    timestamps = [float(i.get("created_utc") or 0) for i in (*comments, *submissions)]
    timestamps = [t for t in timestamps if t]
    leaks = _markup_leaks(public)
    dups = _duplicates(public)
    circ = _circadian(timestamps)
    cad = _cadence(timestamps)
    depth = _thread_depth(comments, submissions)
    text = _slop_and_links(public)

    points: dict[str, int] = {}
    flags: list[str] = []

    if leaks["items"]:
        points["markup_leaks"] = 40 if leaks["items"] >= 3 else 30
        kinds = ", ".join(f"{leaks[k]} {k.replace('_', ' ')}" for k in ("html_tags", "entities", "llm_artifacts") if leaks[k])
        flags.append(f"Pipeline leak: {leaks['items']} item(s) carry raw markup or LLM/scraper artifacts ({kinds})")

    if dups["eligible"] >= 10 and dups["ratio_pct"] >= 10:
        r = dups["ratio_pct"]
        points["duplicates"] = 20 if r >= 50 else 14 if r >= 25 else 7
        flags.append(f"{r}% of {dups['eligible']} substantive items are exact or >85% near-duplicates")

    share = circ["quiet_window_share_pct"]
    if share is not None and share >= 12:
        points["circadian"] = 15 if share >= 20 else 10 if share >= 15 else 5
        flags.append(f"No sleep dip: the quietest 6-hour UTC window still holds {share}% of activity "
                     f"(~25% = perfectly uniform; active in {circ['active_hours']}/24 hours)")

    cv = cad["interval_cv"]
    if cv is not None and cv < 0.7:
        points["interval_regularity"] = 15 if cv < 0.3 else 10 if cv < 0.5 else 4
        flags.append(f"Clockwork cadence: inter-item gap CV {cv} (humans are bursty, typically >1); "
                     f"median gap {cad['median_gap_minutes']} min")

    if cad["peak_day_items"] > BURST_ITEMS_PER_DAY:
        points["burst"] = 10 if cad["peak_day_items"] > 2 * BURST_ITEMS_PER_DAY else 7
        flags.append(f"Volume burst: {cad['peak_day_items']} items on {cad['peak_day']}; "
                     f"{cad['burst_days']} day(s) over {BURST_ITEMS_PER_DAY}")

    ratio = depth["engagement_ratio"]
    if ratio is not None and ratio < 0.2:
        points["thread_depth"] = 10 if ratio < 0.1 else 6
        flags.append(f"Drive-by pattern: {depth['top_level_comments']} top-level comments vs "
                     f"{depth['deep_replies']} deep replies + {depth['submissions']} posts (engagement ratio {ratio})")

    if text["slop_phrase_hits"] >= 3 and (text["slop_items_pct"] >= 10 or text["listicle_comments"] >= 5):
        points["llm_slop"] = 10 if text["slop_items_pct"] >= 25 else 6
        flags.append(f"AI-boilerplate density: {text['slop_phrase_hits']} stock phrases in "
                     f"{text['slop_items_pct']}% of items; {text['listicle_comments']} listicle comments in casual subs")

    if text["link_only_comments"] >= 5 and text["link_only_pct"] >= 20:
        points["link_spam"] = 10 if text["link_only_pct"] >= 40 else 6
        flags.append(f"Link-drop pattern: {text['link_only_comments']} comments ({text['link_only_pct']}%) are a bare URL")

    score = min(100, sum(points.values()))
    tier = "ELEVATED" if score >= TIER_ELEVATED else "MODERATE" if score >= TIER_MODERATE else "LOW"
    if leaks["items"] and tier == "LOW":
        tier = "MODERATE"  # a leak is never "low", whatever else looks human
    return {
        "bot_score": score,
        "tier": tier,
        "flags": flags or [CLEAN_FLAG],
        "components": points,
        "items_considered": len(timestamps),
        "markup_leaks": leaks,
        "duplicates": dups,
        "circadian": circ,
        "cadence": cad,
        "thread_depth": depth,
        "text_patterns": text,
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

    public = _public_items(comments, submissions)
    controversial = _controversial(public)
    shown = {_sample_key(i) for i in (*sample_comments, *sample_posts, *controversial)}
    opinions = _opinion_samples(public, shown)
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
        "controversial_samples": controversial,
        "opinion_samples": opinions,
        "subreddit_matrix": _subreddit_matrix(public),
        "chronological_eras": _chronological_eras(public),
        "public_item_count": len(public),
        "behavioral_anomalies": _behavioral_anomalies(comments, submissions),
        "stylometry": _stylometry(public),
        "automation_signals": _automation_signals(comments, submissions, public),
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
    }

