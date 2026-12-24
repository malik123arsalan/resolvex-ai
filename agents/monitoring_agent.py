import random

from postgrest.exceptions import APIError

from agents.runtime import db
from agents.state import IncidentState


def generate_response_time_incident():
    # Pick a slow response time between 1000ms and 4000ms
    value = random.randint(1000, 4000)
    # Higher response time means higher severity
    severity = "high" if value >= 3000 else "medium" if value >= 2000 else "low"
    return {
        "problem_type": "high_response_time",
        "problem_detail": f"Response time spiked to {value}ms",
        "severity": severity
    }


def generate_cpu_incident():
     # Simulate CPU usage in the danger zone (85% to 99%)
    value = random.randint(85, 99)
    severity = "high" if value >= 95 else "medium" if value >= 90 else "low"
    return {
        "problem_type": "high_cpu_usage",
        "problem_detail": f"CPU usage spiked to {value}%",
        "severity": severity
    }


def generate_memory_incident():
    # Simulate high memory usage (85% to 98%)
    value = random.randint(85, 98)
    severity = "high" if value >= 95 else "medium" if value >= 90 else "low"
    return {
        "problem_type": "memory_leak",
        "problem_detail": f"Memory usage climbed to {value}% and rising",
        "severity": severity
    }


def generate_disk_incident():
    # For disk, LOWER free space is worse, so the comparison is reversed
    free_gb = random.randint(1, 5)
    severity = "high" if free_gb <= 2 else "medium"
    return {
        "problem_type": "disk_space_low",
        "problem_detail": f"Disk usage critical, only {free_gb}GB free",
        "severity": severity
    }


def generate_db_incident():
    # Simulate failed database connections (5 to 20 failures)
    failed = random.randint(5, 20)
    severity = "high" if failed >= 15 else "medium" if failed >= 10 else "low"
    return {
        "problem_type": "database_connection_failure",
        "problem_detail": f"Database connection pool exhausted, {failed} failed connections",
        "severity": severity
    }


# List of all generator functions (stored without brackets, so they are not called yet).
# To support a new incident type, write a new function and add it here.
INCIDENT_GENERATORS = [
    generate_response_time_incident,
    generate_cpu_incident,
    generate_memory_incident,
    generate_disk_incident,
    generate_db_incident,
]


def generate_incident():
    # Randomly choose one generator and run it to get a new incident
    generator = random.choice(INCIDENT_GENERATORS)
    return generator()


def monitoring_node(state: IncidentState) -> dict:
    incident = generate_incident()
    # Retry only a confirmed uniqueness conflict, never an ambiguous network failure.
    for attempt in range(3):
        row = dict(incident, id=random.randint(10000, 99999),
                   thread_id=state["thread_id"], status="detected")
        try:
            result = db().table("incident_log").insert(row).execute()
            if not result.data:
                raise RuntimeError("Incident insert was not confirmed")
            return row
        except APIError as exc:
            if exc.code != "23505" or attempt == 2:
                raise
