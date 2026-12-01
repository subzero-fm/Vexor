"""End-to-end tests for the archive-backed /api/analyze flow.

The whole FastAPI app runs in-process; only the outbound archive HTTP calls
are replaced with an httpx.MockTransport, so no network access is needed.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

import app.archive as archive
from app.account import removal_status
from app.archive import clamp_pages, dedupe_usernames, fetch_history, merge, normalize_username
from app.config import settings
from app.main import app

BASE = {"author": "Test_User", "author_fullname": "t2_abc123", "subreddit": "python"}

USER_INTERACTIONS = [
    {"author": "alice", "count": 7},
    {"author": "Test_User", "count": 99},  # self: excluded
    {"author": "[deleted]", "count": 3},   # excluded
    {"author": "bob", "count": 12},
]
SUB_INTERACTIONS = [
    {"subreddit": "python", "count": 40},  # also in the sampled history
    {"subreddit": "golang", "count": 9},
]


class FakeArchives:
    """Serves canned archive responses. ``mode`` picks the scenario."""

    def __init__(self) -> None:
        self.mode = "ok"
        self.calls: list[str] = []

    def search_calls(self) -> list[str]:
        return [u for u in self.calls if "/search" in u]

    def interaction_calls(self) -> list[str]:
        return [u for u in self.calls if "/interactions/" in u]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(str(req.url))
        arctic = "arctic" in req.url.host
        comments = "comment" in req.url.path

        if self.mode == "down" or (self.mode == "pp_only" and arctic):
            return httpx.Response(429, text="slow down")
        if self.mode == "empty":
            return httpx.Response(200, json={"data": []})

        if "/interactions/" in req.url.path:
            if self.mode == "ix_down":
                return httpx.Response(422, json={"data": None, "error": "Timeout. Maybe slow down a bit"})
            rows = USER_INTERACTIONS if req.url.path.endswith("/users") else SUB_INTERACTIONS
            return httpx.Response(200, json={"data": rows})

        if self.mode == "removals":
            if comments:
                data = [
                    dict(BASE, id="r1", body="preserved text", removed_by_category="moderator",
                         score=3, created_utc=1700000003, permalink="/r/python/comments/x/_/r1/"),
                    dict(BASE, id="r2", body="[deleted]", score=2, created_utc=1700000002),
                    dict(BASE, id="r3", body="fine", score=1, created_utc=1700000001),
                ]
            else:
                data = [
                    dict(BASE, id="q1", title="Self-deleted post", selftext="kept", removed_by_category="deleted",
                         score=9, created_utc=1690000001, permalink="/r/python/comments/q1/t/"),
                ]
            return httpx.Response(200, json={"data": data})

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

    # 4 search streams (one page each: the fixture returns < 100 items) + 2 interaction lookups.
    assert len(fake.search_calls()) == 4
    assert all("author=test_user" in u and "limit=100&sort=desc" in u for u in fake.search_calls())
    assert sorted(fake.interaction_calls()) == [
        "https://arctic-shift.photon-reddit.com/api/users/interactions/subreddits?author=test_user",
        "https://arctic-shift.photon-reddit.com/api/users/interactions/users?author=test_user",
    ]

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


# ─── pagination ──────────────────────────────────────────────────────────────

class PagedArchive:
    """Arctic Shift posts hold ``total`` items (newest created_utc = 10_000,
    one second apart) and honour ``before``. PullPush posts mirror the same
    items, so cross-archive dedup is exercised too. Comments are empty."""

    def __init__(self, total: int, honour_before: bool = True) -> None:
        self.total = total
        self.honour_before = honour_before
        self.befores: list[str | None] = []
        self.items = [{"id": f"p{i}", "created_utc": 10_000 - i, "subreddit": "python"} for i in range(total)]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path, params = req.url.path, req.url.params
        if "/interactions/" in path or "comment" in path:
            return httpx.Response(200, json={"data": []})
        if "arctic" in req.url.host:
            self.befores.append(params.get("before"))
        before = params.get("before")
        pool = self.items
        if before is not None and self.honour_before:
            pool = [i for i in pool if i["created_utc"] < int(before)]
        return httpx.Response(200, json={"data": pool[:100]})


@pytest.fixture
def sleeps(monkeypatch):
    calls: list[float] = []

    async def fake_sleep(seconds):
        calls.append(seconds)

    monkeypatch.setattr(archive, "_sleep", fake_sleep)
    return calls


def run_history(handler, **kw):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await fetch_history("test_user", client=c, **kw)
    return asyncio.run(go())


def test_paginates_backward_with_before_cursor(sleeps):
    server = PagedArchive(total=250)
    h = run_history(server, max_pages=3)
    assert server.befores == [None, "9901", "9801"]  # oldest created_utc of each prior page
    assert len(h["posts"]) == 250                     # deduped across pages and both archives
    assert [p["id"] for p in h["posts"][:2]] == ["p0", "p1"]
    assert h["pages"] == 3


def test_pagination_stops_on_short_page(sleeps):
    server = PagedArchive(total=150)
    h = run_history(server, max_pages=10)
    assert server.befores == [None, "9901"]  # page 2 returned 50 < 100, so stop
    assert len(h["posts"]) == 150


def test_pagination_respects_max_pages(sleeps):
    server = PagedArchive(total=1000)
    h = run_history(server, max_pages=2)
    assert len(server.befores) == 2 and len(h["posts"]) == 200


def test_pagination_stops_when_cursor_is_ignored(sleeps):
    server = PagedArchive(total=500, honour_before=False)
    h = run_history(server, max_pages=10)
    assert len(server.befores) == 2  # second page had no new ids
    assert len(h["posts"]) == 100


def test_delay_between_pages_only(sleeps):
    run_history(PagedArchive(total=250), max_pages=3)
    # 2 inter-page gaps for each of the 2 paged post streams; comment streams are 1 page.
    assert sleeps == [archive.PAGE_DELAY] * 4
    assert archive.PAGE_DELAY == 0.25


@pytest.mark.parametrize("raw, want", [(0, 1), (-3, 1), (3, 3), (10, 10), (50, 10), ("x", 3), (None, 3)])
def test_clamp_pages_hard_caps_at_ten(raw, want):
    assert clamp_pages(raw) == want


def test_max_pages_is_capped_in_fetch(sleeps):
    server = PagedArchive(total=5000)
    h = run_history(server, max_pages=50)
    assert len(server.befores) == 10 and h["pages"] == 10


def test_api_pages_body_and_query(fake, client, monkeypatch):
    seen = []
    real = archive.fetch_history_sync
    monkeypatch.setattr("app.account.fetch_history_sync", lambda n, **kw: seen.append(kw["max_pages"]) or real(n, **kw))

    assert analyze(client, "test_user").status_code == 200
    assert client.post("/api/analyze", json={"username": "test_user", "pages": 5}).status_code == 200
    assert client.post("/api/analyze?pages=7", json={"username": "test_user", "pages": 5}).status_code == 200
    assert seen == [3, 5, 7]
    assert client.post("/api/analyze", json={"username": "test_user", "pages": 11}).status_code == 422
    assert client.post("/api/analyze?pages=0", json={"username": "test_user"}).status_code == 422


# ─── removal tagging ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("item, want", [
    ({"body": "hello"}, "active"),
    ({"body": "[deleted]"}, "deleted_by_user"),
    ({"selftext": "[deleted]"}, "deleted_by_user"),
    ({"author": "[deleted]", "body": "kept"}, "deleted_by_user"),
    ({"body": "[removed]"}, "removed_by_mod"),
    ({"selftext": "[removed]"}, "removed_by_mod"),
    ({"selftext": "original", "removed_by_category": "moderator"}, "removed_by_mod"),
    ({"selftext": "original", "removed_by_category": "automod_filtered"}, "removed_by_mod"),
    ({"selftext": "original", "removed_by_category": "deleted"}, "deleted_by_user"),
    ({"selftext": "original", "removed_by_category": "author"}, "deleted_by_user"),
    ({"selftext": "", "removed_by_category": None}, "active"),
])
def test_removal_status(item, want):
    assert removal_status(item) == want


def test_removal_counts_and_pills(client, fake):
    fake.mode = "removals"
    p = analyze(client, "test_user").json()["profile"]
    rm = p["removal"]
    assert rm["total_items"] == 4
    assert rm["removed_by_mod"] == {"comments": 1, "submissions": 0, "total": 1, "pct": 25.0}
    assert rm["deleted_by_user"] == {"comments": 1, "submissions": 1, "total": 2, "pct": 50.0}

    by_body = {c["body"]: c["removal_status"] for c in p["top_comments"]}
    assert by_body == {"preserved text": "removed_by_mod", "fine": "active"}  # "[deleted]" body is hidden
    assert p["top_submissions"][0]["removal_status"] == "deleted_by_user"


def test_default_fixture_removal_stats(client):
    rm = analyze(client, "test_user").json()["profile"]["removal"]
    assert rm["removed_by_mod"]["total"] == 1 and rm["removed_by_mod"]["pct"] == 33.3
    assert rm["deleted_by_user"]["total"] == 0


def test_demo_has_zero_removals_and_no_interactions(client):
    p = analyze(client, "demo").json()["profile"]
    assert p["removal"]["deleted_by_user"]["total"] == 0
    assert p["interactions"] == {"users": [], "subreddits": [], "subreddits_total": 0, "overlap_count": 0}


# ─── interactions ────────────────────────────────────────────────────────────

def test_interactions_ranked_and_overlap_marked(client):
    ix = analyze(client, "test_user").json()["profile"]["interactions"]
    assert ix["users"] == [{"name": "bob", "count": 12}, {"name": "alice", "count": 7}]
    assert ix["subreddits"] == [
        {"name": "python", "count": 40, "in_sample": True},
        {"name": "golang", "count": 9, "in_sample": False},
    ]
    assert (ix["subreddits_total"], ix["overlap_count"]) == (2, 1)


def test_interaction_failure_degrades_to_empty(client, fake):
    fake.mode = "ix_down"
    r = analyze(client, "test_user")
    assert r.status_code == 200
    ix = r.json()["profile"]["interactions"]
    assert ix["users"] == [] and ix["subreddits"] == []
    assert r.json()["profile"]["fetched_comments"] == 2  # history unaffected


def test_interactions_empty_when_arctic_down(client, fake):
    fake.mode = "pp_only"
    ix = analyze(client, "test_user").json()["profile"]["interactions"]
    assert ix["users"] == [] and ix["subreddits"] == []


def test_interaction_rows_with_odd_shapes_are_tolerated():
    rows = archive._ranked(
        [{"user": "carol", "count": "4"}, {"count": 5}, "junk", {"name": "dan", "count": None}],
        ("author", "user", "username", "name"), set(),
    )
    assert rows == [{"name": "carol", "count": 4}, {"name": "dan", "count": 0}]


def test_hung_interaction_endpoint_times_out_to_empty(client, fake, monkeypatch):
    monkeypatch.setattr(archive, "INTERACTION_TIMEOUT", 0.01)
    orig = fake.__class__.__call__

    def handler(self, req):
        if req.url.path.endswith("/interactions/users"):
            raise httpx.ReadTimeout("hung", request=req)
        return orig(self, req)

    monkeypatch.setattr(fake.__class__, "__call__", handler)
    ix = analyze(client, "test_user").json()["profile"]["interactions"]
    assert ix["users"] == [] and ix["subreddits"][0]["name"] == "python"
