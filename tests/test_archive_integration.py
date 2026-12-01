"""End-to-end tests for the archive-backed /api/analyze flow.

The whole FastAPI app runs in-process; only the outbound archive HTTP calls
are replaced with an httpx.MockTransport, so no network access is needed.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

import app.archive as archive
from app.archive import dedupe_usernames, merge, normalize_username
from app.config import settings
from app.main import app

BASE = {"author": "Test_User", "author_fullname": "t2_abc123", "subreddit": "python"}


class FakeArchives:
    """Serves canned archive responses. ``mode`` picks the scenario."""

    def __init__(self) -> None:
        self.mode = "ok"
        self.calls: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(str(req.url))
        arctic = "arctic" in req.url.host
        comments = "comment" in req.url.path

        if self.mode == "down" or (self.mode == "pp_only" and arctic):
            return httpx.Response(429, text="slow down")
        if self.mode == "empty":
            return httpx.Response(200, json={"data": []})

        if comments:
            data = [
                dict(BASE, id="c1", body="pandas groupby works great", score=5,
                     created_utc=1700000000, permalink="/r/python/comments/x/_/c1/"),
                # String timestamp and no permalink: exercises coercion + link_id fallback.
                dict(BASE, id="c2", body="[removed]", score=1, created_utc="1700100000", link_id="t3_zz"),
            ]
            if not arctic:
                data.append(dict(BASE, id="c1", body="dup from pullpush", score=99, created_utc=1700000000))
        else:
            data = [
                dict(BASE, id="p1", title="Notebook for charts", selftext="hi", url="https://example.org/a",
                     score=12, num_comments=3, created_utc=1690000000,
                     permalink="/r/python/comments/p1/t/", over_18=False),
            ]
            if not arctic:
                data.append(dict(BASE, id="p1", title="dup", score=0, created_utc=1690000000))
        return httpx.Response(200, json={"data": data})


@pytest.fixture
def fake(monkeypatch):
    fake = FakeArchives()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        archive.httpx, "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(fake), **kw),
    )
    # Force the offline heuristic summary regardless of the developer's .env.
    monkeypatch.setattr(settings, "openai_api_key", "")
    return fake


@pytest.fixture
def client(fake):
    return TestClient(app)


def analyze(client, username):
    return client.post("/api/analyze", json={"username": username})


# ─── unit: normalization and dedup ───────────────────────────────────────────

@pytest.mark.parametrize("raw, want", [
    ("u/bob", "bob"),
    ("/u/bob/", "bob"),
    ("@bob", "bob"),
    ("https://old.reddit.com/user/Bob/comments?x=1", "Bob"),
    ("  user/bob#a ", "bob"),
    ("", ""),
    (None, ""),
])
def test_normalize_username(raw, want):
    assert normalize_username(raw) == want


def test_dedupe_usernames_case_insensitive_keeps_first_spelling():
    assert dedupe_usernames(["u/Bob", "bob", "https://reddit.com/u/BOB/", "", "al"]) == ["Bob", "al"]


def test_merge_first_copy_wins_drops_missing_ids_newest_first():
    merged = merge(
        [{"id": "a", "created_utc": 1, "src": "arctic"}, {"id": None}, {"id": "c", "created_utc": "5"}],
        [{"id": "a", "created_utc": 1, "src": "pullpush"}, {"id": "b", "created_utc": 3}],
    )
    assert [x["id"] for x in merged] == ["c", "b", "a"]
    assert merged[2]["src"] == "arctic"


# ─── end-to-end through the API ──────────────────────────────────────────────

def test_health_reports_archive_source(client):
    assert client.get("/api/health").json()["data_source"] == "archives"


def test_demo_needs_no_archives(client, fake):
    data = analyze(client, "demo").json()
    assert data["demo"] and data["profile"]["total_karma"] == 20730
    assert fake.calls == []


def test_analyze_merges_and_maps_archive_data(client, fake):
    r = analyze(client, "https://old.reddit.com/user/test_user/")
    assert r.status_code == 200, r.text
    p = r.json()["profile"]

    assert len(fake.calls) == 4
    assert all("author=test_user" in u and "limit=100&sort=desc" in u for u in fake.calls)

    assert (p["username"], p["id"]) == ("Test_User", "abc123")
    assert (p["fetched_comments"], p["fetched_submissions"]) == (2, 1)
    assert p["sources"] == ["Arctic Shift", "PullPush"] and not p["arctic_down"]

    # Account-level fields the archives can't supply are unknown, not zero.
    assert p["account_age_days"] is None and p["total_karma"] is None
    assert p["sampled_score"] == 18
    assert p["earliest_item_iso"].startswith("2023-07-22")

    top = p["top_comments"][0]
    assert top["body"] == "pandas groupby works great"  # Arctic Shift copy kept
    assert top["permalink"] == "https://www.reddit.com/r/python/comments/x/_/c1/"
    assert p["top_submissions"][0]["permalink"].startswith("https://www.reddit.com/r/python/")
    assert p["top_domains"] == [{"domain": "example.org", "count": 1}]


def test_comment_permalink_falls_back_to_link_id():
    from app.account import to_comment
    c = to_comment(dict(BASE, id="c2", body="x", created_utc="1700100000", link_id="t3_zz"))
    assert c["permalink"] == "https://www.reddit.com/r/python/comments/zz/_/c2/"
    assert c["created_utc"] == 1700100000.0


def test_heuristic_summary_uses_archive_wording(client):
    summary = analyze(client, "test_user").json()["summary"]
    assert "archived activity going back to 2023-07-22" in summary
    assert "combined score across sampled items" in summary


def test_pullpush_only_is_flagged(client, fake):
    fake.mode = "pp_only"
    p = analyze(client, "u/test_user").json()["profile"]
    assert p["sources"] == ["PullPush"] and p["arctic_down"]


def test_both_archives_down_is_503(client, fake):
    fake.mode = "down"
    assert analyze(client, "test_user").status_code == 503


def test_no_history_is_404(client, fake):
    fake.mode = "empty"
    assert analyze(client, "test_user").status_code == 404


def test_invalid_username_rejected_before_any_request(client, fake):
    r = analyze(client, "bad name&sort=asc")
    assert r.status_code == 400
    assert fake.calls == []


def test_frontend_is_served(client):
    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
