"""Archive fetching from Arctic Shift + PullPush.

Ported from Rosint's ``scripts/lib/archive.mjs`` (fetchHistory / merge /
safeFetch) and ``src/normalizeUsername.js``, then extended:

* Posts + comments from each archive, 100 items per request, newest first.
  The four streams run concurrently; each paginates backward on its own by
  passing ``before=<oldest created_utc seen>`` until a page returns fewer
  than 100 items, stops making progress, or ``max_pages`` is reached. Pages
  within a stream are spaced by ``PAGE_DELAY`` seconds to stay polite.
  With ``max_pages=1`` behaviour is identical to the original Rosint port.
* No retries or backoff. Any failure (network error, non-2xx including 429,
  undecodable JSON) yields ``[]``. A failed *first* page marks that source
  as down; a failure on a later page just keeps the pages already fetched.
* Results are merged Arctic Shift first, deduped on ``id`` across all pages
  and both archives (first occurrence wins), then sorted newest first.
* Arctic Shift's interaction endpoints (who the user replies to, where they
  are active) are fetched alongside and degrade to ``[]`` on any failure.
  They are slow or refused (HTTP 422 "Timeout") for very large accounts,
  so they use a shorter ``INTERACTION_TIMEOUT``.

Node's ``fetch`` has no timeout; here each request times out after
``timeout`` seconds (default 30) and is treated like any other failure.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Iterable
from urllib.parse import quote

import httpx

ARCTIC = "https://arctic-shift.photon-reddit.com"
PULLPUSH = "https://api.pullpush.io"
LIMIT = 100
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_PAGES = 3
MAX_PAGES_CAP = 10
PAGE_DELAY = 0.25
# Interaction lookups are optional extras and can hang on big accounts, so
# they get a shorter leash than the history fetch they run alongside.
INTERACTION_TIMEOUT = 20.0

_URL_PREFIX = re.compile(r"^https?://(www\.|old\.|new\.)?reddit\.com", re.IGNORECASE)
_USER_PREFIX = re.compile(r"^(u|user)/", re.IGNORECASE)
_TRAILING = re.compile(r"[/?#].*$", re.DOTALL)


def normalize_username(value: Any) -> str:
    """Strip @, leading slashes, reddit URLs, and u/ or user/ prefixes."""
    s = str(value or "").strip()
    s = _URL_PREFIX.sub("", s)
    s = re.sub(r"^/+", "", s)
    s = _USER_PREFIX.sub("", s)
    s = re.sub(r"^@", "", s)
    s = _TRAILING.sub("", s).strip()
    return s


def dedupe_usernames(names: Iterable[Any]) -> list[str]:
    """Normalize names and drop case-insensitive duplicates, keeping order.

    "u/bob", "Bob" and "https://reddit.com/user/bob/" collapse to one entry
    (the first spelling seen), as in triage.mjs.
    """
    seen: set[str] = set()
    out: list[str] = []
    for n in names:
        clean = normalize_username(n)
        key = clean.lower()
        if clean and key not in seen:
            seen.add(key)
            out.append(clean)
    return out


def clamp_pages(value: Any) -> int:
    """Coerce a page count into [1, MAX_PAGES_CAP]."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = DEFAULT_MAX_PAGES
    return max(1, min(MAX_PAGES_CAP, n))


def _created(item: dict) -> float:
    # JS `(x.created_utc || 0)` with numeric coercion during subtraction.
    try:
        return float(item.get("created_utc") or 0)
    except (TypeError, ValueError):
        return 0.0


def merge(a: list, b: list) -> list[dict]:
    """Concatenate, drop items without an id or with a seen id, newest first."""
    seen: set = set()
    out: list[dict] = []
    for item in [*a, *b]:
        if not isinstance(item, dict):
            continue
        item_id = item.get("id")
        if item_id and item_id not in seen:
            seen.add(item_id)
            out.append(item)
    # sorted() is stable, matching JS Array.prototype.sort for equal keys.
    return sorted(out, key=_created, reverse=True)


async def _sleep(seconds: float) -> None:
    # Indirection so tests can observe/skip the inter-page delay.
    await asyncio.sleep(seconds)


async def _safe_fetch(client: httpx.AsyncClient, url: str, timeout=httpx.USE_CLIENT_DEFAULT) -> tuple[list, bool]:
    """Return (data, ok). Never raises for network/HTTP/JSON problems."""
    try:
        res = await client.get(url, headers={"Accept": "application/json"}, timeout=timeout)
        if not res.is_success:
            return [], False
        payload = res.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        return (data if isinstance(data, list) else []), True
    except (httpx.HTTPError, ValueError):
        return [], False


async def _paginate(client: httpx.AsyncClient, url: str, max_pages: int) -> tuple[list, bool]:
    """Walk one search endpoint backward in time. Returns (items, first_page_ok)."""
    items: list = []
    seen: set = set()
    before: int | None = None
    first_ok = False

    for page in range(max_pages):
        if page:
            await _sleep(PAGE_DELAY)
        data, ok = await _safe_fetch(client, url if before is None else f"{url}&before={before}")
        if not ok:
            break
        if page == 0:
            first_ok = True

        fresh = [i for i in data if isinstance(i, dict) and i.get("id") and i["id"] not in seen]
        seen.update(i["id"] for i in fresh)
        items.extend(data)

        if len(data) < LIMIT or not fresh:
            break
        stamps = [_created(i) for i in data if isinstance(i, dict) and _created(i)]
        if not stamps:
            break
        oldest = int(min(stamps))
        if before is not None and oldest >= before:
            break  # cursor isn't moving; stop instead of looping on the same page
        before = oldest

    return items, first_ok


def _ranked(data: list, keys: tuple[str, ...], exclude: set[str]) -> list[dict]:
    """Normalize interaction rows to ``{"name", "count"}``, highest count first."""
    out: list[dict] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        name = next((row[k] for k in keys if row.get(k)), None)
        if not name or str(name).lower() in exclude:
            continue
        try:
            count = int(row.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
        out.append({"name": str(name), "count": count})
    return sorted(out, key=lambda r: r["count"], reverse=True)


async def fetch_user_interactions(client: httpx.AsyncClient, user: str) -> list[dict]:
    """Accounts this user most often replies to. ``[]`` on any failure."""
    data, _ = await _safe_fetch(client, f"{ARCTIC}/api/users/interactions/users?author={quote(user, safe='')}", INTERACTION_TIMEOUT)
    return _ranked(data, ("author", "user", "username", "name"), {user.lower(), "[deleted]"})


async def fetch_subreddit_interactions(client: httpx.AsyncClient, user: str) -> list[dict]:
    """Subreddits this user is most active in, all-time. ``[]`` on any failure."""
    data, _ = await _safe_fetch(client, f"{ARCTIC}/api/users/interactions/subreddits?author={quote(user, safe='')}", INTERACTION_TIMEOUT)
    return _ranked(data, ("subreddit", "name"), set())


async def fetch_history(
    raw_user: Any,
    *,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> dict:
    """Fetch and merge a user's archived posts, comments, and interactions.

    Returns ``{"user", "sources", "posts", "comments", "arctic_down",
    "pages", "interactions": {"users", "subreddits"}}``.
    Raises ``ValueError`` only if the username is empty after normalization.
    """
    user = normalize_username(raw_user)
    if not user:
        raise ValueError("Empty username after normalization")
    pages = clamp_pages(max_pages)

    qs = f"limit={LIMIT}&sort=desc&author={quote(user, safe='')}"
    urls = [
        f"{ARCTIC}/api/posts/search?{qs}",
        f"{PULLPUSH}/reddit/search/submission/?test&{qs}",
        f"{ARCTIC}/api/comments/search?{qs}",
        f"{PULLPUSH}/reddit/search/comment/?test&{qs}",
    ]

    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(timeout=timeout)
    try:
        (ap, ap_ok), (pp, pp_ok), (ac, ac_ok), (pc, pc_ok), users, subs = await asyncio.gather(
            *(_paginate(client, u, pages) for u in urls),
            fetch_user_interactions(client, user),
            fetch_subreddit_interactions(client, user),
        )
    finally:
        if owns_client:
            await client.aclose()

    sources = []
    if ap_ok or ac_ok:
        sources.append("Arctic Shift")
    if pp_ok or pc_ok:
        sources.append("PullPush")

    return {
        "user": user,
        "sources": sources,
        "posts": merge(ap, pp),
        "comments": merge(ac, pc),
        "arctic_down": not ap_ok and not ac_ok,
        "pages": pages,
        "interactions": {"users": users, "subreddits": subs},
    }


def fetch_history_sync(
    raw_user: Any,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> dict:
    """Blocking wrapper for sync code (e.g. FastAPI ``def`` endpoints, which
    run in a worker thread with no event loop). Don't call from async code;
    ``await fetch_history(...)`` there instead."""
    return asyncio.run(fetch_history(raw_user, timeout=timeout, max_pages=max_pages))
