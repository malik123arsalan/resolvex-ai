import asyncio
import os
import random
import sqlite3
import uuid
from threading import Lock
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import StateGraph, START, END
from langgraph.types import Command

from agents.state import IncidentState
from agents.monitoring_agent import monitoring_node
from agents.detective_agent import detective_node
from agents.planning_agent import planning_node
from agents.human_approval_agent import auto_apply_node, notify_node, human_approval_node
from agents.report_agent import report_node
from agents.runtime import db, log, StateConflict


def route_by_risk(state):
    if state.get("status") != "planned" or not state.get("fix_plan"):
        return END
    if (state.get("risk_level") == "low" and state.get("severity") == "low"
            and state.get("confidence", 0) >= 0.8):
        return "auto_apply"
    return "notify"


def entry(state):
    if "id" not in state:
        return "monitoring"
    if state["status"] == "planned":
        return route_by_risk(state)
    return {"detected": "detective", "analyzed": "planning",
            "pending_approval": "human_approval", "approved_resolved": "report",
            "auto_resolved": "report"}.get(state["status"], END)


def build_graph(saver):
    builder = StateGraph(IncidentState)
    for name, node in (("monitoring", monitoring_node), ("detective", detective_node),
                       ("planning", planning_node), ("auto_apply", auto_apply_node),
                       ("notify", notify_node), ("human_approval", human_approval_node),
                       ("report", report_node)):
        builder.add_node(name, node)
    builder.add_conditional_edges(START, entry, list(builder.nodes) + [END])
    builder.add_edge("monitoring", "detective")
    builder.add_conditional_edges("detective", lambda s: "planning" if s["status"] == "analyzed" else END,
                                  ["planning", END])
    builder.add_conditional_edges("planning", route_by_risk, ["notify", "auto_apply", END])
    builder.add_edge("notify", "human_approval")
    builder.add_conditional_edges("human_approval",
                                  lambda s: "report" if s["status"] == "approved_resolved" else END,
                                  ["report", END])
    builder.add_edge("auto_apply", "report")
    builder.add_edge("report", END)
    return builder.compile(checkpointer=saver)


path = Path(os.getenv("CHECKPOINT_PATH", ".runtime/checkpoints.sqlite"))
path.parent.mkdir(parents=True, exist_ok=True)
graph = build_graph(SqliteSaver(sqlite3.connect(str(path), check_same_thread=False)))


_locks = [Lock() for _ in range(64)]


def incident_lock(incident_id):
    return _locks[int(incident_id) % len(_locks)]


def config_for(thread_id):
    return {"configurable": {"thread_id": thread_id}}


def from_row(row):
    return {key: row[key] for key in IncidentState.__annotations__ if key in row}


def decide(row, decision):
    config = config_for(row["thread_id"])
    snapshot = graph.get_state(config)
    if not snapshot.values or (snapshot.values.get("id") == row["id"]
                               and snapshot.values.get("status") == "planned"):
        # An ephemeral disk can disappear, or the server may stop after the
        # pending write. Rebuild just the interrupt without repeating Slack.
        graph.invoke(from_row(row), config=config)
        snapshot = graph.get_state(config)
    if ("human_approval" not in snapshot.next or
            any(snapshot.values.get(key) != row.get(key)
                for key in ("id", "thread_id", "status", "fix_plan", "risk_level"))):
        raise StateConflict()
    return graph.invoke(Command(resume=decision), config=config)


def recover():
    # Pending approvals are intentionally idle. Only resume machine-owned work.
    rows = (db().table("incident_log").select("*")
            .in_("status", ["detected", "analyzed", "planned", "approved_resolved", "auto_resolved"])
            .not_.is_("thread_id", "null").order("created_at").limit(50).execute().data)
    for row in rows:
        if not row.get("thread_id"):
            continue
        try:
            with incident_lock(row["id"]):
                current = (db().table("incident_log").select("*").eq("id", row["id"])
                           .eq("status", row["status"]).eq("thread_id", row["thread_id"]).execute())
                if not current.data:
                    continue
                row = current.data[0]
                config = config_for(row["thread_id"])
                snapshot = graph.get_state(config)
                if snapshot.values and snapshot.values.get("id") != row["id"]:
                    continue
                graph.invoke(from_row(row), config=config)
        except Exception as exc:
            log.warning("Recovery deferred for %s (%s)", row["id"], type(exc).__name__)


async def start_pipeline():
    ticks = 0
    while True:
        if ticks % 10 == 0:
            try:
                await asyncio.to_thread(recover)
            except Exception as exc:
                log.warning("Recovery unavailable (%s)", type(exc).__name__)
        if os.getenv("ENABLE_SIMULATION", "true").lower() == "true" and random.random() < 0.3:
            thread = str(uuid.uuid4())
            try:
                await asyncio.to_thread(graph.invoke, {"thread_id": thread}, config=config_for(thread))
            except Exception as exc:
                log.warning("Simulation interrupted (%s)", type(exc).__name__)
        ticks += 1
        await asyncio.sleep(30)
