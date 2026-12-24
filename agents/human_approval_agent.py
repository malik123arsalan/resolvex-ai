import os

import requests
from langgraph.types import interrupt

from agents.runtime import transition, log
from agents.state import IncidentState


def auto_apply_node(state: IncidentState) -> dict:
    # Simulation only. A failed database write must never route to a report.
    return transition(state, "auto_resolved")


def notify_node(state: IncidentState) -> dict:
    # LangGraph replays a node from the beginning after interrupt. Keep network
    # side effects in a separate node and commit pending status before notifying.
    result = transition(state, "pending_approval")
    url = os.getenv("SLACK_WEBHOOK_URL")
    if url:
        try:
            message = (f"ResolveX simulation #{state['id']} needs approval "
                       f"({state['risk_level']} risk). Review the plan in the dashboard.")
            response = requests.post(url, json={"text": message}, timeout=(3, 5),
                                     allow_redirects=False)
            if response.status_code != 200:
                log.warning("Notification declined for incident %s", state["id"])
        except requests.RequestException:
            log.warning("Notification unavailable for incident %s", state["id"])
    return result


def human_approval_node(state: IncidentState) -> dict:
    decision = interrupt({"incident_id": state["id"], "fix_plan": state["fix_plan"],
                          "risk_level": state["risk_level"]})
    statuses = {"approve": "approved_resolved", "reject": "rejected"}
    if decision not in statuses:
        raise ValueError("Unknown decision")
    return transition(state, statuses[decision])
