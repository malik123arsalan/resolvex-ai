"""All integrations are replaced locally. No account, model, or webhook required."""
import os
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

os.environ.update(ALLOW_DEMO_WRITES="true", ENABLE_PIPELINE="false", ENABLE_HISTORY="false",
                  CHECKPOINT_PATH=":memory:", PYTHON_DOTENV_DISABLED="1",
                  LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")

from langgraph.checkpoint.sqlite import SqliteSaver
from fastapi.testclient import TestClient
import graph
import main
from agents import runtime, monitoring_agent, report_agent, inference


class Query:
    def __init__(self, rows):
        self.rows, self.filters = rows, []
        self.action = "select"

    def select(self, *args):
        return self

    def eq(self, key, value):
        self.filters.append(lambda row: row.get(key) == value)
        return self

    def in_(self, key, values):
        self.filters.append(lambda row: row.get(key) in values)
        return self

    @property
    def not_(self):
        return self

    def is_(self, key, value):
        self.filters.append(lambda row: row.get(key) is not None)
        return self

    def order(self, *args, **kwargs):
        return self

    def limit(self, *args):
        return self

    def insert(self, data):
        self.action, self.data = "insert", data
        return self

    def update(self, data):
        self.action, self.data = "update", data
        return self

    def execute(self):
        rows = [r for r in self.rows if all(check(r) for check in self.filters)]
        if self.action == "insert":
            self.rows.append(self.data.copy())
            rows = self.rows[-1:]
        if self.action == "update":
            for row in rows:
                row.update(self.data)
        return SimpleNamespace(data=[row.copy() for row in rows])


@pytest.fixture
def store(monkeypatch):
    tables = {"incident_log": [], "incident_reports": []}
    def database():
        return SimpleNamespace(table=lambda name: Query(tables[name]))
    for module in (main, graph, runtime, monitoring_agent, report_agent):
        monkeypatch.setattr(module, "db", database)
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("OPERATOR_TOKEN", raising=False)
    monkeypatch.setattr(inference, "model", Mock(side_effect=AssertionError("No model connected")))
    with sqlite3.connect(":memory:", check_same_thread=False) as conn:
        monkeypatch.setattr(graph, "graph", graph.build_graph(SqliteSaver(conn)))
        yield tables
    conn.close()


@pytest.fixture
def client(store):
    with TestClient(main.app) as api:
        yield api


@pytest.fixture
def pending(store):
    row = dict(id=42, thread_id="test-thread", problem_type="high_cpu_usage",
               problem_detail="CPU at 99%", severity="high", status="pending_approval",
               root_cause="Possible job backlog", fix_plan="Pause batch job", risk_level="medium")
    store["incident_log"].append(row)
    return row
