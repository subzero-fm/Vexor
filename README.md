# redditor-profile

Web tool that reads a Reddit account’s archived public posts and comments from [Arctic Shift](https://arctic-shift.photon-reddit.com) and [PullPush](https://pullpush.io), then builds a short OSINT-style dossier: communities, cadence, vocabulary, a weak UTC-hour hint, and a narrative summary.

It is a sketch of **how someone uses Reddit**, not a real-world identity report. Do not use it to harass, dox, or stalk anyone.

## How this is put together

1. **Collect** — `app/archive.py` queries both archives in parallel (newest 100 posts + 100 comments each), merges them, and dedupes by item id. `app/account.py` maps that into the analyzer’s input shape.
2. **Measure** — subreddit mix, karma, posting hours (UTC), word frequencies, top samples.
3. **Narrate** — optional LLM dossier with anti-doxxing instructions. Without an API key you still get a stats sketch.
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

Optional: set `OPENAI_API_KEY` (any OpenAI-compatible base URL works).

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

- At most the newest 100 posts and 100 comments per archive. This is a sample, not a full history.
- Archives have no account-level data: creation date, official karma, avatar, and mod/verified flags show as unknown. The “Score (sample)” stat is the summed score of sampled items, as captured when archived.
- If neither archive responds the lookup fails with 503. If only one responds, the dossier notes which source it came from.
- Archives can hold content the author later edited or deleted.
- Hour-of-day is a weak timezone signal.
