"""Deterministic realistic demo GitHub commit events for offline exploration."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any


DEMO_REPOS = [
    ("you/personal-life-api", "Python"),
    ("you/system-detective", "Python"),
    ("you/weather-canvas", "JavaScript"),
    ("you/scroll-mirror", "TypeScript"),
]

DEMO_MESSAGES = [
    ("feat: add unified /api/v1/feed pagination and filtering", "Supports filtering by source, event type, repo, and full-text query."),
    ("fix: handle empty repositories without failing sync", "GitHub returns HTTP 409 for newly initialized repos with zero commits."),
    ("refactor: extract BaseConnector protocol for future life streams", "Prepares clean plugin boundary for reading lists, workouts, and sleep logs."),
    ("feat: compute daily active streaks in /api/v1/summary", "Tracks both current streak and longest streak from UTC event dates."),
    ("style: tighten heatmap cell contrast and keyboard focus states", "Improves readability on dark backgrounds."),
    ("perf: add SQLite index on events.occurred_at", "Keeps timeline queries fast as history grows across years."),
    ("feat: expose /api/v1/export for full data ownership", "Downloads your entire life feed database as structured JSON."),
    ("chore: add unit tests for commit normalization edge cases", "Covers missing bodies, fork metadata, and invalid URL schemes."),
    ("feat: log CPU spike culprit snapshots every 2 seconds", "Correlates top active process with sudden RAM and disk I/O bursts."),
    ("feat: map hourly barometric pressure to flow-field turbulence", "Produces unique generative posters from local weather archives."),
    ("docs: document optional X-API-Key header for write endpoints", "Keeps local setup frictionless while allowing protected self-hosting."),
    ("fix: normalize timezone offsets to UTC ISO-8601 strings", "Prevents sorting glitches across synced commits and manual events."),
    ("feat: add rate-limit header tracking to GitHub connector", "Surfaces remaining API quota after every sync run."),
    ("refactor: render commit cards safely with HTML escaping", "Ensures arbitrary commit messages can never inject markup."),
]


def build_demo_events(days: int = 84) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    events: list[dict[str, Any]] = []

    # Create a satisfying, organic-looking commit cadence with a current streak
    day_pattern = [
        0, 1, 2, 0, 1, 3, 2, 1, 0, 2, 4, 1, 0, 1,
        2, 3, 1, 0, 0, 2, 1, 3, 2, 1, 2, 0, 1, 2,
    ]
    msg_idx = 0
    for days_ago in range(days - 1, -1, -1):
        count = day_pattern[days_ago % len(day_pattern)]
        if days_ago < 6:
            count = max(1, count)  # ensure an active streak today
        for slot in range(count):
            repo_full, language = DEMO_REPOS[(days_ago + slot) % len(DEMO_REPOS)]
            title, body = DEMO_MESSAGES[msg_idx % len(DEMO_MESSAGES)]
            msg_idx += 1
            occurred = now - timedelta(days=days_ago, hours=(slot * 3 + (days_ago % 5)))
            raw_seed = f"demo-{days_ago}-{slot}-{title}"
            sha = hashlib.sha1(raw_seed.encode("utf-8")).hexdigest()
            events.append(
                {
                    "external_id": f"demo:github:commit:{sha}",
                    "source": "github",
                    "event_type": "commit",
                    "title": title,
                    "summary": body,
                    "url": f"https://github.com/{repo_full}/commit/{sha}",
                    "occurred_at": occurred.isoformat().replace("+00:00", "Z"),
                    "tags": ["github", "commit", language.lower(), "demo"],
                    "metadata": {
                        "repo": repo_full,
                        "repo_name": repo_full.split("/")[1],
                        "sha": sha,
                        "short_sha": sha[:7],
                        "author": "demo-user",
                        "language": language,
                        "is_fork": False,
                        "stars": 12 + (msg_idx % 9),
                    },
                    "is_demo": True,
                }
            )
    return events
