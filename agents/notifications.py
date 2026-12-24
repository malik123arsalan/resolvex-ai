"""Slack alerts are advisory. The durable queue is the source of truth."""
import os
import re
import time
from urllib.parse import urlsplit

import requests

from agents.runtime import log


def slack_url():
    if os.getenv("ENABLE_SLACK", "false").lower() != "true":
        return None
    url = os.getenv("SLACK_WEBHOOK_URL", "").strip()
    if not url:
        return None
    try:
        parts = urlsplit(url)
        if (parts.scheme == "https" and parts.netloc in {"hooks.slack.com", "hooks.slack-gov.com"}
                and re.fullmatch(r"/services/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", parts.path)
                and not parts.query and not parts.fragment):
            return url
    except ValueError:
        pass
    log.warning("Slack webhook format invalid. Check the server configuration.")
    return None


def alert(state):
    url = slack_url()
    if not url:
        return False
    risk = state.get("risk_level")
    if risk not in {"low", "medium", "high"}:
        risk = "unknown"
    message = (f"ResolveX simulation #{int(state['id'])} needs approval "
               f"({risk} risk). Review the plan in the dashboard.")
    payload = {"text": message, "unfurl_links": False, "unfurl_media": False}
    try:
        for attempt in range(2):
            response = requests.post(url, json=payload, timeout=(3, 5), allow_redirects=False)
            if response.status_code == 200 and response.text.strip() == "ok":
                return True
            if not attempt and response.status_code == 429:
                delay = response.headers.get("Retry-After", "")
                if delay.isdecimal() and len(delay) <= 2 and 1 <= int(delay) <= 5:
                    time.sleep(int(delay))
                    continue
            log.warning("Slack declined incident %s (HTTP %s)", state["id"], response.status_code)
            break
    except requests.RequestException:
        # A timeout can mean delivered but unacknowledged. Do not resend.
        log.warning("Slack delivery unconfirmed for incident %s", state["id"])
    return False
