from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.analyzer import analyze
from app.config import settings
from app.demo import demo_raw
from app.account import ArchiveUnavailable, fetch_account
from app.archive import DEFAULT_MAX_PAGES, MAX_PAGES_CAP, normalize_username
from app.summarizer import llm_summary

ROOT = Path(__file__).resolve().parent
app = FastAPI(title="redditor-profile", version="0.1.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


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
        "llm_configured": bool(settings.openai_api_key),
    }


@app.get("/api/demo")
def demo():
    profile = analyze(demo_raw())
    summary, source = llm_summary(profile)
    profile.pop("llm_excerpt", None)
    return {"profile": profile, "summary": summary, "summary_source": source, "demo": True}


@app.post("/api/analyze")
def analyze_user(
    body: AnalyzeRequest,
    pages: int | None = Query(default=None, ge=1, le=MAX_PAGES_CAP, description="Overrides body.pages"),
):
    if normalize_username(body.username).lower() in {"demo", "demo_user"}:
        return demo()
    try:
        raw = fetch_account(body.username, pages=pages if pages is not None else body.pages)
        profile = analyze(raw)
        summary, source = llm_summary(profile)
        profile.pop("llm_excerpt", None)
        return {"profile": profile, "summary": summary, "summary_source": source, "demo": False}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ArchiveUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Archive lookup failed: {exc}") from exc
