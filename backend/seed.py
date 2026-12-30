"""First-boot database seeding for locations, config, and resume."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .db import utc_now_iso

DEFAULT_LOCATIONS: list[dict[str, Any]] = [
    {
        "name": "Remote (US)",
        "search_terms": ["Remote"],
        "builtin_slug": None,
        "enabled": True,
        "location_notes": "Must be genuinely Remote (US), not hybrid or onsite.",
    },
]

DEFAULT_CONFIG: dict[str, Any] = {
    "target_roles": [],
    "experience_range": "0\u20133 years",
    "blocked_titles": ["Intern"],
    "blocked_cohorts": [],
    "confidence_threshold": 80,
    "lookback_hours": 48,
    "global_scoring_notes": "",
    "clearance_status": "None",
    "company_watchlists": [],
    "notification_threshold": None,
    "webhook_url": None,
    "enabled_sources": {
        "jobspy": True,
        "builtin": True,
        "watchlists": True,
        "usajobs": True,
        "remotive": True,
    },
    "followup_days": 7,
}

DEFAULT_RESUME_FILENAME = "resume_template.md"

DEFAULT_RESUME_CONTENT = """# Your Name

> **Getting Started:** Replace this template in **Settings & Resume** by uploading your `.pdf` or `.md` resume, or paste your experience directly below. The AI scorer uses this text alongside your target roles and scoring preferences to evaluate jobs across any industry (finance, healthcare, marketing, operations, engineering, design, and more).

---

## Summary

Brief overview of your background, core domain strengths, and the types of roles you are targeting.

---

## Experience

### Job Title — Company Name *(Start Date–Present)*
- Highlight key accomplishments, measurable outcomes, and responsibilities relevant to your target roles.
- Include tools, methodologies, systems, or domain expertise you use day to day.

### Previous Role — Organization Name *(Start Date–End Date)*
- Describe impact, projects led, and cross-functional collaboration.

---

## Education & Certifications

- **Degree / Program** — Institution Name *(Year)*
- **Certifications / Licenses:** *(Optional — e.g., CPA, PMP, RN, AWS, Series 7)*

---

## Skills

- **Core Competencies:** *(Add your domain skills, software, platforms, languages, or analytical methods)*
"""


def seed_if_empty(conn: sqlite3.Connection) -> None:
    """Seed initial data on first boot without re-seeding user-deleted locations on restart.

    - Seeds `locations` ONLY when both `locations` and `config` tables are empty.
    - Seeds `config` if empty.
    - Seeds `resume` if empty.
    """
    locations_count = conn.execute("SELECT COUNT(*) FROM locations").fetchone()[0]
    config_count = conn.execute("SELECT COUNT(*) FROM config").fetchone()[0]
    resume_count = conn.execute("SELECT COUNT(*) FROM resume").fetchone()[0]

    now = utc_now_iso()
    changed = False

    if locations_count == 0 and config_count == 0:
        for loc in DEFAULT_LOCATIONS:
            conn.execute(
                """
                INSERT INTO locations (
                    name, search_terms, enabled, builtin_slug, location_notes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    loc["name"],
                    json.dumps(loc["search_terms"]),
                    1 if loc["enabled"] else 0,
                    loc["builtin_slug"],
                    loc["location_notes"],
                    now,
                ),
            )
        changed = True

    if config_count == 0:
        conn.execute(
            "INSERT INTO config (id, data, updated_at) VALUES (1, ?, ?)",
            (json.dumps(DEFAULT_CONFIG), now),
        )
        changed = True

    if resume_count == 0:
        conn.execute(
            "INSERT INTO resume (id, content, filename, updated_at) VALUES (1, ?, ?, ?)",
            (DEFAULT_RESUME_CONTENT, DEFAULT_RESUME_FILENAME, now),
        )
        changed = True

    if changed:
        conn.commit()
