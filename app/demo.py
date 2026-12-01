from __future__ import annotations

from datetime import datetime, timedelta, timezone

NOW = datetime.now(timezone.utc)
CREATED = NOW - timedelta(days=2840)


def demo_raw() -> dict:
    comments = []
    submissions = []
    subs = [
        ("datascience", 40),
        ("python", 28),
        ("osint", 18),
        ("soccer", 16),
        ("AskReddit", 12),
        ("books", 8),
    ]
    bodies = [
        "I usually start with public sources before touching any paid datasets.",
        "pandas groupby plus a simple chart gets you 80% of the way there.",
        "This looks like a timezone artifact more than a smoking gun.",
        "Have you tried the official API instead of scraping?",
        "That memoir was slower than I expected but the last third is great.",
        "Match thread energy is undefeated on Saturday mornings.",
    ]
    idx = 0
    for sub, count in subs:
        for i in range(count):
            ts = (NOW - timedelta(days=i * 3, hours=(i * 5) % 24)).timestamp()
            comments.append(
                {
                    "id": f"c{idx}",
                    "subreddit": sub,
                    "body": bodies[idx % len(bodies)],
                    "score": 4 + (idx % 40),
                    "created_utc": ts,
                    "permalink": f"https://www.reddit.com/r/{sub}/comments/demo/{idx}",
                    "controversiality": 0,
                }
            )
            idx += 1

    titles = [
        "Notes on collecting public social data without being a pest",
        "A small Python notebook for subreddit frequency charts",
        "Weekend reading thread: narrative nonfiction",
    ]
    for i, title in enumerate(titles):
        submissions.append(
            {
                "id": f"p{i}",
                "subreddit": ["osint", "python", "books"][i],
                "title": title,
                "selftext": "Public-source notes, nothing private.",
                "url": "https://www.reddit.com/r/osint/",
                "is_self": True,
                "score": 20 + i * 12,
                "num_comments": 8 + i,
                "created_utc": (NOW - timedelta(days=20 * (i + 1))).timestamp(),
                "permalink": f"https://www.reddit.com/r/osint/comments/demo_post_{i}",
                "over_18": False,
            }
        )

    return {
        "username": "demo_user",
        "id": "demo",
        "created_utc": CREATED.timestamp(),
        "comment_karma": 18420,
        "link_karma": 2310,
        "total_karma": 20730,
        "is_mod": False,
        "is_gold": False,
        "has_verified_email": True,
        "verified": False,
        "icon_img": "",
        "comments": comments,
        "submissions": submissions,
        "demo": True,
    }
