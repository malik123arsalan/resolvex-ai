import re
from typing import Literal

from pydantic import Field, field_validator

from agents.history import lookup as check_similar_past_fixes
from agents.inference import Output, infer
from agents.runtime import transition, failed
from agents.state import IncidentState


def check_rollback_availability(service_name: str = "general") -> str:
    return "Rollback availability is unverified. Confirm the last stable release before changes."


def estimate_downtime(fix_type: str) -> str:
    # Typical downtime for each kind of fix
    downtime_estimates = {
        "restart": "Simulation estimate only: under 30 seconds.",
        "config_change": "Simulation estimate only: none, hot-reloadable.",
        "code_deployment": "Simulation estimate only: 2-5 minutes during rollout.",
        "scaling": "Simulation estimate only: none, scales without interruption."
    }
    # Unknown fix types get a cautious default message
    return downtime_estimates.get(fix_type, "Simulation estimate only: unknown, assume moderate risk.")


class FixPlan(Output):
    fix_description: str = Field(max_length=700)
    risk_level: Literal["low", "medium", "high"]
    reasoning: str = Field(max_length=500)

    @field_validator("risk_level", mode="before")
    @classmethod
    def normalize(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


AVAILABLE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_rollback_availability",
            "description": "Check if a stable previous version exists that the system could roll back to if this fix fails.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_name": {
                        "type": "string",
                        "description": "The name of the affected service, or 'general' if unknown."
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "estimate_downtime",
            "description": "Estimate how much downtime a proposed fix would cause, based on the type of fix.",
            "parameters": {
                "type": "object",
                "properties": {
                    "fix_type": {
                        "type": "string",
                        "description": "The category of fix being considered: restart, config_change, code_deployment, or scaling."
                    }
                },
                "required": ["fix_type"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "check_similar_past_fixes",
            "description": "Search past resolved incidents to see if a similar fix was applied before and how it went.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "A description of the root cause to search for similar past fixes."
                    }
                },
                "required": ["query"]
            }
        }
    }
]

# Maps tool name (string) to the real Python function.
# The LLM only returns a tool name as text, so we look up the function here.
TOOL_FUNCTIONS = {
    "check_rollback_availability": check_rollback_availability,
    "estimate_downtime": estimate_downtime,
    "check_similar_past_fixes": check_similar_past_fixes
}


def planning_node(state: IncidentState) -> dict:
    try:
        plan = infer(
            FixPlan,
            "Propose a reversible fix, state its risk, explain how to verify it and when "
            "to roll back. Use at least medium risk for disruptions or uncertain diagnoses.",
            {key: state.get(key) for key in
             ("problem_type", "problem_detail", "severity", "root_cause", "confidence")},
            AVAILABLE_TOOLS, TOOL_FUNCTIONS,
        )
    except Exception as exc:
        return failed(state, "planning_failed", exc)
    risk = plan.risk_level
    text = f"Fix: {plan.fix_description} | Reasoning: {plan.reasoning}"
    disruptive = re.search(
        r"\b(restart|reboot|delete|drop|truncate|purge|disable|rollback|roll back|"
        r"migrate|failover|shut down|terminate|kill|redeploy|deploy|overwrite)\b",
        plan.fix_description, flags=re.IGNORECASE,
    )
    if risk == "low" and (disruptive or state.get("confidence", 0) < 0.8 or state["severity"] != "low"):
        risk = "medium"
        text += " | Manual review required by the risk policy."
    return transition(state, "planned", fix_plan=text, risk_level=risk)
