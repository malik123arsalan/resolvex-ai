from pydantic import Field, field_validator

from agents.history import lookup as search_past_incidents
from agents.inference import Output, infer
from agents.runtime import transition, failed
from agents.state import IncidentState


def check_recent_deployments(service_name: str = "general") -> str:
    return "Deployment history is not connected. Timing and causation are unknown."


def check_server_logs(problem_type: str = "general") -> str:
    checks = {
        "high_response_time": "Compare upstream latency and database pool wait times.",
        "high_cpu_usage": "Check per-process CPU usage and background jobs.",
        "memory_leak": "Compare heap growth before and after garbage collection.",
        "disk_space_low": "Inspect filesystem utilization and log rotation.",
        "database_connection_failure": "Check pool utilization, connectivity and connection limits.",
    }
    return "No live logs. Suggested diagnostic: " + checks.get(problem_type, "Inspect service logs.")


class RootCauseAnalysis(Output):
    root_cause: str = Field(max_length=500)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    explanation: str = Field(max_length=700)

    @field_validator("confidence", mode="before")
    @classmethod
    def parse_confidence(cls, value):
        if isinstance(value, bool):
            raise ValueError("Expected a confidence score")
        if isinstance(value, str):
            value = value.strip().lower()
            return {"low": 0.3, "medium": 0.6, "high": 0.9}.get(value, value)
        return value


AVAILABLE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_past_incidents",
            "description": "Search the database of past resolved incidents to find a similar case and its root cause.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "A description of the current incident to search for similar past cases."
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "check_recent_deployments",
            "description": "Check if there was a recent code or infrastructure deployment that could explain the incident.",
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
            "name": "check_server_logs",
            "description": "Check server logs for error patterns related to a specific problem type.",
            "parameters": {
                "type": "object",
                "properties": {
                    "problem_type": {
                        "type": "string",
                        "description": "The type of problem, e.g. high_response_time, high_cpu_usage, memory_leak, disk_space_low, database_connection_failure."
                    }
                },
                "required": []
            }
        }
    }
]

# ── Maps tool name (string) to actual Python function — used to execute the tool the LLM picks ──
# The LLM only returns a tool name as text, so we look up the real function here.
TOOL_FUNCTIONS = {
    "search_past_incidents": search_past_incidents,
    "check_recent_deployments": check_recent_deployments,
    "check_server_logs": check_server_logs
}


def detective_node(state: IncidentState) -> dict:
    try:
        result = infer(
            RootCauseAnalysis,
            "Give a probable cause, confidence from 0 to 1, and a verification step in "
            "the explanation. A symptom alone is insufficient for high confidence.",
            {key: state[key] for key in ("problem_type", "problem_detail", "severity")},
            AVAILABLE_TOOLS, TOOL_FUNCTIONS,
        )
    except Exception as exc:
        return failed(state, "detective_failed", exc)
    cause = f"Hypothesis: {result.root_cause} | Evidence and checks: {result.explanation}"
    return {**transition(state, "analyzed", root_cause=cause), "confidence": result.confidence}
