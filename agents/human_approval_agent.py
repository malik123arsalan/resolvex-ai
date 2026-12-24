from langgraph.types import interrupt

from agents.runtime import transition
from agents.notifications import alert
from agents.state import IncidentState


def auto_apply_node(state: IncidentState) -> dict:
    # Simulation only. A failed database write must never route to a report.
    return transition(state, "auto_resolved")


def notify_node(state: IncidentState) -> dict:
    # LangGraph replays a node from the beginning after interrupt. Keep network
    # side effects in a separate node and commit pending status before notifying.
    result = transition(state, "pending_approval")
    alert(state)
    return result


def human_approval_node(state: IncidentState) -> dict:
    decision = interrupt({"incident_id": state["id"], "fix_plan": state["fix_plan"],
                          "risk_level": state["risk_level"]})
    statuses = {"approve": "approved_resolved", "reject": "rejected"}
    if decision not in statuses:
        raise ValueError("Unknown decision")
    return transition(state, statuses[decision])
