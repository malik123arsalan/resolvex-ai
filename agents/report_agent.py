from pydantic import Field

from agents.history import remember
from agents.inference import Output, infer
from agents.runtime import db, log, transition
from agents.state import IncidentState


class IncidentReport(Output):
    summary: str = Field(max_length=300)
    root_cause_recap: str = Field(max_length=200)
    fix_applied: str = Field(max_length=200)
    outcome: str = Field(max_length=150)
    additional_notes: str = Field(max_length=200, min_length=0, default="")


def generate_report(state: IncidentState):
    # Never let generated prose overrule the actual approval outcome.
    outcome = ("Simulation approved by reviewer. Service recovery was not measured."
               if state["status"] == "approved_resolved" else
               "Simulated automatic resolution. Service recovery was not measured.")
    try:
        report = infer(
            IncidentReport,
            "Summarize this simulation. Keep the cause hypothetical. Describe the proposed "
            "plan, never claim real changes, measured results or a duration.",
            {key: state[key] for key in ("problem_type", "problem_detail", "root_cause",
                                         "fix_plan", "severity", "risk_level", "status")},
        )
        report.outcome = outcome
        return report
    except Exception as exc:
        log.warning("Using factual report fallback (%s)", type(exc).__name__)
        return IncidentReport(
            summary=state["problem_detail"][:300],
            root_cause_recap=state["root_cause"][:200],
            fix_applied=state["fix_plan"][:200],
            outcome=outcome,
            additional_notes="Generated from stored incident fields. AI summary unavailable.",
        )


def report_node(state: IncidentState) -> dict:
    if state["status"] not in {"approved_resolved", "auto_resolved"}:
        raise ValueError("Report requires a resolved incident")
    # Recover from a crash between the two database writes without regenerating.
    reports = db().table("incident_reports")
    existing = reports.select("incident_id").eq("incident_id", state["id"]).limit(1).execute()
    if existing.data:
        return transition(state, "reported")
    report = generate_report(state)
    saved = db().table("incident_reports").insert(
        {"incident_id": state["id"], **report.model_dump()}
    ).execute()
    if not saved.data:
        raise RuntimeError("Report insert was not confirmed")
    result = transition(state, "reported")
    remember(state["id"], report)
    return result
