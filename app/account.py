"""Turn archive history into the raw account shape ``analyzer.analyze`` reads.

Replaces the old PRAW client. Archives only have posts and comments, so
account-level fields (creation date, official karma, avatar, mod/gold/verified
flags) are not available and are returned as ``None`` / ``False`` rather than
invented. ``created_utc`` is left unknown; the earliest archived item is
reported separately as ``earliest_item_utc``.
"""

from __future__ import annotations

import re

from app.archive import DEFAULT_MAX_PAGES, fetch_history_sync, normalize_username

# Reddit usernames: 3–20 chars of letters, digits, _ and -.
USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{3,20}$")


# removed_by_category values Reddit uses when the *author* removed the item.
# Every other non-empty value (moderator, automod_filtered, reddit,
# anti_evil_ops, copyright_takedown, ...) is a removal by someone else.
_SELF_REMOVAL_CATEGORIES = {"deleted", "author"}

REMOVAL_STATUSES = ("active", "deleted_by_user", "removed_by_mod")


class ArchiveUnavailable(RuntimeError):
    """Neither archive answered."""


def removal_status(item: dict) -> str:
    """Classify an archived post/comment as active, user-deleted, or mod-removed.

    Archives often keep the original text while later metadata records the
    removal, so ``removed_by_category`` is checked alongside the text markers.
    """
    texts = (item.get("body"), item.get("selftext"))
    category = item.get("removed_by_category")
    if (
        item.get("author") == "[deleted]"
        or "[deleted]" in texts
        or category in _SELF_REMOVAL_CATEGORIES
    ):
        return "deleted_by_user"
    if "[removed]" in texts or category:
        return "removed_by_mod"
    return "active"


def _absolute(permalink: str | None) -> str:
    if not permalink:
        return ""
    if permalink.startswith("http"):
        return permalink
    return "https://www.reddit.com" + (permalink if permalink.startswith("/") else "/" + permalink)


def _comment_permalink(c: dict) -> str:
    if c.get("permalink"):
        return _absolute(c["permalink"])
    link = str(c.get("link_id") or "").removeprefix("t3_")
    if link and c.get("subreddit") and c.get("id"):
        return f"https://www.reddit.com/r/{c['subreddit']}/comments/{link}/_/{c['id']}/"
    return ""


def _num(value, cast=float):
    try:
        return cast(value or 0)
    except (TypeError, ValueError):
        return cast(0)


def to_comment(c: dict) -> dict:
    return {
        "id": str(c.get("id")),
        "subreddit": str(c.get("subreddit") or ""),
        "body": c.get("body") or "",
        "score": _num(c.get("score"), int),
        "created_utc": _num(c.get("created_utc")),
        "permalink": _comment_permalink(c),
        "controversiality": _num(c.get("controversiality"), int),
        "parent_id": str(c.get("parent_id") or ""),  # t1_ = reply in a thread, t3_ = top-level
        "removal_status": removal_status(c),
    }


def to_submission(p: dict) -> dict:
    return {
        "id": str(p.get("id")),
        "subreddit": str(p.get("subreddit") or ""),
        "title": p.get("title") or "",
        "selftext": (p.get("selftext") or "")[:4000],
        "url": p.get("url") or "",
        "is_self": bool(p.get("is_self")),
        "score": _num(p.get("score"), int),
        "num_comments": _num(p.get("num_comments"), int),
        "created_utc": _num(p.get("created_utc")),
        "permalink": _absolute(p.get("permalink")),
        "over_18": bool(p.get("over_18")),
        "removal_status": removal_status(p),
    }


def validate_username(raw: str) -> str:
    name = normalize_username(raw)
    if not USERNAME_RE.match(name):
        raise ValueError(f"'{raw}' is not a valid Reddit username")
    return name


def build_account(history: dict) -> dict:
    """Map an ``archive.fetch_history`` result to the analyzer's raw shape."""
    comments = [to_comment(c) for c in history["comments"]]
    submissions = [to_submission(p) for p in history["posts"]]
    items = [*history["comments"], *history["posts"]]

    # Archives carry the author's canonical casing and fullname on each item.
    author = next((i.get("author") for i in items if i.get("author") not in (None, "[deleted]")), None)
    fullname = next((i.get("author_fullname") for i in items if i.get("author_fullname")), None)
    stamps = [x["created_utc"] for x in (*comments, *submissions) if x["created_utc"]]

    return {
        "username": author or history["user"],
        "id": str(fullname).removeprefix("t2_") if fullname else None,
        "created_utc": None,
        "earliest_item_utc": min(stamps) if stamps else None,
        "comment_karma": None,
        "link_karma": None,
        "total_karma": None,
        "is_mod": False,
        "is_gold": False,
        "has_verified_email": False,
        "verified": False,
        "icon_img": "",
        "sources": history["sources"],
        "arctic_down": history["arctic_down"],
        "pages": history.get("pages", 1),
        "interactions": history.get("interactions") or {"users": [], "subreddits": []},
        "comments": comments,
        "submissions": submissions,
    }


def fetch_account(username: str, pages: int = DEFAULT_MAX_PAGES) -> dict:
    """Fetch a user's archived history in the analyzer's raw shape.

    Raises ValueError (bad name), ArchiveUnavailable (no archive answered),
    or LookupError (archives answered but hold nothing for this name).
    """
    name = validate_username(username)
    history = fetch_history_sync(name, max_pages=pages)
    if not history["sources"]:
        raise ArchiveUnavailable("Neither Arctic Shift nor PullPush responded. Try again shortly.")
    if not history["posts"] and not history["comments"]:
        raise LookupError(f"No archived posts or comments found for u/{name}")
    return build_account(history)
