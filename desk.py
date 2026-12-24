"""Presentation helpers shared by the dashboard and offline tests."""
from datetime import datetime, timezone
from html import escape
import json
from hashlib import sha256
import os
import requests


def label(value):
    return str(value or "Unknown").replace("_", " ").capitalize()


def stamp(value):
    try:
        date = datetime.fromisoformat(str(value))
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return date.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M")
    except (ValueError, TypeError, OverflowError):
        return "Time unavailable"


def field(value, fallback="Unavailable"):
    return escape(str(value or fallback), quote=True)


def review_version(row):
    # Compare the plan the operator saw against the current Supabase row.
    values = [row.get(k) for k in ("thread_id", "fix_plan", "risk_level", "root_cause", "severity")]
    return sha256(json.dumps(values).encode()).hexdigest()


def send_decision(row, decision, token=None):
    base = os.getenv("FASTAPI_BASE_URL", "https://resolvex-ai-backend.onrender.com").rstrip("/")
    if token and not base.startswith(("https://", "http://127.0.0.1:", "http://localhost:")):
        return False, "Operator access requires a secure backend URL."
    headers = {"X-Operator-Token": token} if token else {}
    headers["X-Plan-Version"] = review_version(row)
    try:
        response = requests.post(f"{base}/incidents/{int(row['id'])}/{decision}",
                                 headers=headers, timeout=(10, 90), allow_redirects=False)
        if response.status_code == 403:
            return False, "Operator authorization required. Check your access and retry."
        if response.status_code in (404, 409):
            return False, "This incident changed or is no longer pending. Refresh the queue."
        body = response.json()
        if (response.status_code in (200, 202) and isinstance(body, dict)
                and body.get("message") and "error" not in body):
            if response.status_code == 202:
                return True, "Approval saved. The report is pending."
            return True, f"Incident #{row['id']} " + ("approved." if decision == "approve" else "rejected.")
    except (requests.RequestException, ValueError):
        pass
    return False, "Decision could not be confirmed. Refresh the queue before trying again."


def trail(row):
    status = row.get("status")
    steps = ["Detected", "Analyzed", "Planned", "Review", "Reported"]
    position = {"detected": 0, "analyzed": 1, "planned": 2, "pending_approval": 3,
                "auto_resolved": 3, "approved_resolved": 3, "reported": 4,
                "rejected": 3, "detective_failed": 1, "planning_failed": 2}.get(status)
    if position is None:
        return field(label(status))
    if status in ("approved_resolved", "auto_resolved", "rejected", "detective_failed", "planning_failed"):
        steps[position] = label(status)
    if status == "reported":
        steps[3] = "Resolved"
    parts = []
    for i, step in enumerate(steps):
        tone = "done" if i < position else "future"
        if i == position:
            tone = ("waiting" if status == "pending_approval" else
                    "failed" if status.endswith("_failed") or status == "rejected" else "current")
        current = ' aria-current="step"' if i == position else ""
        parts.append(f'<li class="{tone}"{current}>{step}</li>')
    return '<ol class="trail" aria-label="Incident progress">' + "".join(parts) + "</ol>"
