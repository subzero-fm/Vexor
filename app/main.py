from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.analyzer import analyze, digest_items
from app.demo import demo_raw
from app.account import ArchiveUnavailable, fetch_account
from app.archive import DEFAULT_MAX_PAGES, MAX_PAGES_CAP, normalize_username
from app.summarizer import claude_path, heuristic_summary, summarize_detail, summary_mode

ROOT = Path(__file__).resolve().parent
app = FastAPI(title="redditor-profile", version="0.1.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

# Profiles awaiting a deferred narrative, keyed by an unguessable id. Held
# server-side so /api/summary only ever summarizes profiles this server built;
# it can't be used to pipe arbitrary text through the local `claude` login.
PENDING_TTL = 15 * 60
PENDING_MAX = 32
_pending: OrderedDict[str, tuple[float, dict, list]] = OrderedDict()
_pending_lock = threading.Lock()


def _stash(profile: dict, items: list[dict]) -> str:
    sid = secrets.token_urlsafe(16)
    now = time.monotonic()
    with _pending_lock:
        for key in [k for k, (t, *_) in _pending.items() if now - t > PENDING_TTL]:
            del _pending[key]
        _pending[sid] = (now, profile, items)
        while len(_pending) > PENDING_MAX:
            _pending.popitem(last=False)
    return sid


def _claim(sid: str) -> tuple[dict, list] | None:
    with _pending_lock:
        entry = _pending.pop(sid, None)
    if not entry or time.monotonic() - entry[0] > PENDING_TTL:
        return None
    return entry[1], entry[2]


def _respond(raw: dict, *, demo: bool, defer: bool) -> dict:
    """Full response, or (defer) the dashboard now plus an id for the narrative.

    The full-archive digest items stay server-side; only the profile is
    returned to the browser."""
    profile = analyze(raw)
    items = digest_items(raw)
    if defer and claude_path() is not None:
        return {
            "profile": profile,
            "summary": heuristic_summary(profile),
            "summary_source": "heuristic",
            "summary_pending": True,
            "summary_mode": summary_mode(items),
            "summary_id": _stash(profile, items),
            "demo": demo,
        }
    r = summarize_detail(profile, items)
    return {"profile": profile, "summary_pending": False, "demo": demo, **r}


class AnalyzeRequest(BaseModel):
    # Generous cap: profile URLs are accepted and normalized server-side.
    username: str = Field(min_length=1, max_length=200)
    # Pages of 100 per archive stream, walked backward in time.
    pages: int = Field(default=DEFAULT_MAX_PAGES, ge=1, le=MAX_PAGES_CAP)


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "data_source": "archives",
        "claude_available": claude_path() is not None,
    }


DEFER_HELP = "Return the dashboard immediately; fetch the Claude narrative from /api/summary/{summary_id}"


@app.get("/api/demo")
def demo(defer_summary: bool = Query(default=False, description=DEFER_HELP)):
    return _respond(demo_raw(), demo=True, defer=defer_summary)


@app.post("/api/analyze")
def analyze_user(
    body: AnalyzeRequest,
    pages: int | None = Query(default=None, ge=1, le=MAX_PAGES_CAP, description="Overrides body.pages"),
    defer_summary: bool = Query(default=False, description=DEFER_HELP),
):
    if normalize_username(body.username).lower() in {"demo", "demo_user"}:
        return demo(defer_summary=defer_summary)
    try:
        raw = fetch_account(body.username, pages=pages if pages is not None else body.pages)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ArchiveUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Archive lookup failed: {exc}") from exc
    return _respond(raw, demo=False, defer=defer_summary)


@app.get("/api/summary/{summary_id}")
def deferred_summary(summary_id: str):
    """One-shot: generates the narrative for a deferred /api/analyze result."""
    claimed = _claim(summary_id)
    if claimed is None:
        raise HTTPException(status_code=404, detail="Unknown or expired summary id. Run the analysis again.")
    profile, items = claimed
    return summarize_detail(profile, items)
