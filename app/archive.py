"""Archive fetching from Arctic Shift + PullPush.

Ported from Rosint's ``scripts/lib/archive.mjs`` (fetchHistory / merge /
safeFetch) and ``src/normalizeUsername.js``. Behaviour is kept identical:

* Four requests in parallel: posts + comments from each archive, 100 items
  each, newest first.
* No retries or backoff. Any failure (network error, non-2xx including 429,
  undecodable JSON) makes that request yield ``[]`` and ``ok=False``. Callers
  learn which archives answered via ``sources`` / ``arctic_down`` instead of
  getting an exception.
* Results are merged Arctic Shift first, deduped on ``id`` (first occurrence
  wins, so Arctic Shift's copy is kept), then sorted by ``created_utc`` desc.

One deliberate difference: Node's ``fetch`` has no timeout, which would let a
hung archive stall a web request forever. Here each request times out after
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


async def _safe_fetch(client: httpx.AsyncClient, url: str) -> tuple[list, bool]:
    """Return (data, ok). Never raises for network/HTTP/JSON problems."""
    try:
        res = await client.get(url, headers={"Accept": "application/json"})
        if not res.is_success:
            return [], False
        payload = res.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        return (data if isinstance(data, list) else []), True
    except (httpx.HTTPError, ValueError):
        return [], False


async def fetch_history(
    raw_user: Any,
    *,
    client: httpx.AsyncClient | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Fetch and merge a user's archived posts and comments.

    Returns ``{"user", "sources", "posts", "comments", "arctic_down"}``.
    Raises ``ValueError`` only if the username is empty after normalization.
    """
    user = normalize_username(raw_user)
    if not user:
        raise ValueError("Empty username after normalization")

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
        (ap, ap_ok), (pp, pp_ok), (ac, ac_ok), (pc, pc_ok) = await asyncio.gather(
            *(_safe_fetch(client, u) for u in urls)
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
    }


def fetch_history_sync(raw_user: Any, *, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Blocking wrapper for sync code (e.g. FastAPI ``def`` endpoints, which
    run in a worker thread with no event loop). Don't call from async code;
    ``await fetch_history(...)`` there instead."""
    return asyncio.run(fetch_history(raw_user, timeout=timeout))
