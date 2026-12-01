from __future__ import annotations

import httpx

from app.config import settings

SYSTEM_PROMPT = """You write OSINT-style dossiers from PUBLIC Reddit activity only.

Rules:
- Summarize interests, communities, posting style, and likely topics of expertise.
- Use cautious language ("appears", "often posts in").
- Do NOT assert a real-world legal name, workplace, home address, phone, school, or exact location as fact.
- Do NOT try to deanonymize the person. Timezone hints from UTC hours are weak — mention them as a weak signal only.
- Ignore jokes, copypasta, and one-off comments when they conflict with a long-running pattern.
- If the sample is thin, say so.
- Structure the answer as:
  1. Snapshot (3-5 sentences)
  2. Communities & interests
  3. Voice & behavior
  4. Caveats
"""


def heuristic_summary(profile: dict) -> str:
    username = profile.get("username") or "unknown"
    age = profile.get("account_age_days")
    if age is None:
        since = (profile.get("earliest_item_iso") or "")[:10] or "an unknown date"
        tenure = f"archived activity going back to {since}"
    else:
        tenure = f"about {round(age / 365.25, 1)} years on Reddit ({age} days)"
    karma = profile.get("total_karma")
    karma_note = (
        f"{karma:,} total karma"
        if karma is not None
        else f"{profile.get('sampled_score', 0):,} combined score across sampled items"
    )
    subs = profile.get("subreddits") or []
    top = ", ".join(f"r/{s['name']}" for s in subs[:8]) or "no recent communities"
    cadence = profile.get("posts_per_day") or 0
    hours = profile.get("hourly_utc") or [0] * 24
    peak_hour = hours.index(max(hours)) if any(hours) else None
    hour_note = (
        f" Most sampled activity lands around {peak_hour:02d}:00 UTC, which is a weak timezone hint at best."
        if peak_hour is not None
        else ""
    )
    words = ", ".join(w["word"] for w in (profile.get("top_words") or [])[:12]) or "not enough text"
    return (
        f"u/{username} has {tenure}, "
        f"{karma_note}, and "
        f"{profile.get('fetched_comments', 0)} comments plus "
        f"{profile.get('fetched_submissions', 0)} submissions in this sample. "
        f"They post roughly {cadence} items/day across the sampled window, mainly in {top}. "
        f"Recurring vocabulary includes {words}.{hour_note}\n\n"
        "This is a statistical sketch of archived public posts, not an identity report. "
        "Set OPENAI_API_KEY for a richer narrative summary."
    )


def llm_summary(profile: dict) -> tuple[str, str]:
    """Return (text, source) where source is 'llm' or 'heuristic'."""
    if not settings.openai_api_key:
        return heuristic_summary(profile), "heuristic"

    payload = {
        "model": settings.openai_model,
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "Write a dossier from this public activity sample.\n\n"
                    + (profile.get("llm_excerpt") or "")
                ),
            },
        ],
    }
    url = settings.openai_base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.openai_api_key}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=60.0) as client:
            response = client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"].strip()
            if not text:
                raise ValueError("empty model response")
            return text, "llm"
    except Exception:
        return heuristic_summary(profile) + "\n\n(LLM summary failed; showing the stats sketch instead.)", "heuristic"
