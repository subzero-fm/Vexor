# redditor-profile

Web tool that reads a Reddit account’s archived public posts and comments from [Arctic Shift](https://arctic-shift.photon-reddit.com) and [PullPush](https://pullpush.io), then builds a short OSINT-style dossier: communities, cadence, vocabulary, a weak UTC-hour hint, and a narrative summary.

It is a sketch of **how someone uses Reddit**, not a real-world identity report. Do not use it to harass, dox, or stalk anyone.

## How this is put together

1. **Collect** — `app/archive.py` queries both archives in parallel, paging backward with `before=` (default 3 pages of 100 per stream, max 10, 0.25s between pages), merges them, and dedupes by item id. It also asks Arctic Shift who the user replies to and where they’re active. `app/account.py` maps everything into the analyzer’s input shape and tags each item `active`, `deleted_by_user`, or `removed_by_mod`.
2. **Measure** — subreddit mix, score, posting hours (UTC), word frequencies, top- and lowest-scoring public items, dormancy gaps (>60 days) and primary-subreddit shifts, recurring phrases and tone ratios, deleted/removed share, top reply partners, and overlap between all-time and sampled subreddits.
3. **Narrate** — `app/summarizer.py` sends an aggregate JSON packet to the local `claude` CLI over stdin and gets back a public-persona breakdown in four parts: expertise, friction points, activity rhythms, voice. The packet holds only metrics and excerpts of still-public items. It never includes deleted/removed text, hour-of-day data, or other users’ names. The CLI runs with no tools, MCP servers, or settings files, and the prompt forbids guessing identity, location, or personal details.
4. **Show** — FastAPI + a single-page dossier UI.

## Setup

```bash
cd ~/Developer/redditor-profile
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

No Reddit credentials are needed.

Optional: install [Claude Code](https://claude.com/claude-code) so `claude` is on your PATH and you're signed in. The narrative summary then runs `claude -p --model sonnet` locally. Without it, or if it takes more than `CLAUDE_TIMEOUT` (default 90s), you get a deterministic stats sketch instead. Tune with `CLAUDE_MODEL`, `CLAUDE_TIMEOUT`, `CLAUDE_ENABLED` in `.env`.

```bash
uvicorn app.main:app --reload --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). **Load demo** works offline.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The suite runs the full app in-process against mocked archive responses; no network needed.

## Limits

- At most `pages × 100` posts and comments per archive (`pages` in the request body or `?pages=`, 1–10, default 3). This is a sample, not a full history.
- Arctic Shift’s interaction endpoints often refuse very large accounts (HTTP 422 “Timeout”). Those sections then show as empty; the rest of the dossier is unaffected.
- `removed_by_mod` covers every removal not made by the author (moderators, AutoModerator, Reddit admins, takedowns).
- Archives have no account-level data: creation date, official karma, avatar, and mod/verified flags show as unknown. The “Score (sample)” stat is the summed score of sampled items, as captured when archived.
- If neither archive responds the lookup fails with 503. If only one responds, the dossier notes which source it came from.
- Archives can hold content the author later edited or deleted.
- Hour-of-day is a weak timezone signal.
