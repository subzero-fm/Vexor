# Vexor

**Multi-archive Reddit behavioral profiling, rhetorical forensics, and cadence telemetry — zero API keys required.**

Vexor reads a Reddit account's archived public history from [Arctic Shift](https://arctic-shift.photon-reddit.com) and [PullPush](https://pullpush.io) and turns it into a dossier of *how that account uses Reddit*: where it posts, how it argues, how it's received, and whether its activity looks automated. An optional narrative is written by your local [Claude Code](https://claude.com/claude-code) CLI.

> **Use it responsibly.** Vexor sketches a public Reddit persona, not a real-world identity. Don't use it to harass, dox, or stalk anyone. It never reads deleted or removed text, never sends hour-of-day data or other users' names to the model, and the model is told not to guess identity, location, or personal details.

## What's in a dossier

| Panel | What it shows |
|---|---|
| **Subject file** | Account age (when known), item counts, cadence, deleted-by-user / removed-by-mod rates |
| **Summary** | Six-section narrative: recurring arguments, strengths, friction points, rhetoric, community evolution, and argument quality (including a strict cross-thread consistency check). Falls back to a stats sketch without Claude. |
| **Communities, hours, vocabulary** | Subreddit mix, UTC hour heat, frequent words, highest- and lowest-scoring public items |
| **Activity anomalies** | Dormancy gaps over 60 days and sudden primary-community shifts |
| **Bot & inauthenticity telemetry** | 0–100 score from independent layers: markup/LLM pipeline leaks, exact and near-duplicate text, sleep-dip depth, interval regularity and daily bursts, thread depth, AI boilerplate, bare links, dormant-to-civic pivots, single-topic concentration, off-platform solicitation. Every point is itemised. |
| **Reception baseline** | Median, IQR, and 10% trimmed mean for comments and posts, plus a breakout / positive / baseline / downvoted split |
| **Discourse civility & helpfulness** | Helpful-language rate vs directed hostility (attacks aimed at another user, not swearing) as a 0–100 score |
| **Voice & tone, tone by community** | Stylometry, recurring phrases, and per-subreddit tone with mod-removed / self-deleted rates |
| **Eras, interactions, overlap** | Early / mid / recent comparison, top reply partners, all-time vs sampled subreddits |

All heuristics are signals, not verdicts: a copy-paste FAQ answer, a night-shift worker, or a one-hobby account can each trip a single layer.

## Quick start

Requires Python 3.12+.

```bash
git clone https://github.com/<your-username>/Vexor.git
cd Vexor
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

Open <http://127.0.0.1:8000>. **Load demo** works offline. No Reddit credentials or API keys are needed.

### Optional: Claude narrative

Install [Claude Code](https://claude.com/claude-code) so `claude` is on your `PATH` and you're signed in. Vexor then runs it locally with no tools, MCP servers, or settings files, sending an aggregate JSON packet over stdin. Large archives use two passes: Haiku digests chronological chunks, then Sonnet writes the report. Without the CLI, or past `CLAUDE_TIMEOUT`, you get a deterministic stats sketch.

| Variable | Default | Purpose |
|---|---|---|
| `CLAUDE_ENABLED` | `true` | Turn the narrative off entirely |
| `CLAUDE_BIN` | `claude` | Path to the CLI |
| `CLAUDE_MODEL` | `sonnet` | Model for the final report |
| `CLAUDE_TIMEOUT` | `90` | Seconds before falling back to the stats sketch |

## How it works

1. **Collect** (`app/archive.py`, `app/account.py`): queries both archives in parallel, pages back in time (`pages` × 100 items per stream, 1–10, default 3), merges and dedupes, and tags every item `active`, `deleted_by_user`, or `removed_by_mod`.
2. **Measure** (`app/analyzer.py`): computes every panel above. Text analysis uses still-public items only; deleted and removed items contribute counts and timestamps, never text.
3. **Narrate** (`app/summarizer.py`): builds the model packet from aggregates and public excerpts, with `u/` mentions redacted and no hour-of-day or interaction-graph usernames.
4. **Show** (`app/main.py`, `app/static/`): FastAPI plus a single-page Y2K HUD.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The suite runs the whole app in-process against mocked archive responses and a stubbed Claude CLI, so it needs no network. CI runs it on Python 3.12–3.14.

## Limits

- A sample, not a full history: at most `pages × 100` items per archive stream.
- Archives have no account-level data: creation date, official karma, avatar, and mod/verified flags show as unknown. "Score (sample)" sums the scores captured at archive time.
- Arctic Shift's interaction endpoints often time out on very large accounts; those panels then show empty.
- `removed_by_mod` covers every removal not made by the author (moderators, AutoModerator, admins, takedowns).
- If neither archive responds the lookup returns 503; if only one responds, the dossier says which.
- UTC hour-of-day is a weak and easily misread timezone signal.

## License

[MIT](LICENSE)
