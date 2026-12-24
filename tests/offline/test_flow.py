from types import SimpleNamespace
from unittest.mock import Mock
from concurrent.futures import ThreadPoolExecutor
import json

import pytest
import requests
from pydantic import ValidationError
from postgrest.exceptions import APIError

from desk import review_version
import main
import graph
from agents import inference, monitoring_agent, history, report_agent, runtime
from agents.detective_agent import RootCauseAnalysis, check_recent_deployments
from agents.planning_agent import FixPlan, check_rollback_availability


def reply(value):
    return SimpleNamespace(content=json.dumps(value), tool_calls=[])


def simulate(monkeypatch, severity="low", confidence=0.9, risk="low", broken=None):
    incident = dict(problem_type="high_cpu_usage", problem_detail="CPU load", severity=severity)
    monkeypatch.setattr(monitoring_agent, "generate_incident", lambda: incident)
    responses = [reply(None), reply(dict(root_cause="Likely workload", confidence=confidence,
                                        explanation="Check process usage"))]
    if broken == "detective":
        responses = [reply(None), reply({}), reply({})]
    else:
        responses += [reply(None), reply(dict(fix_description="Throttle queue",
                                              reasoning="Limit concurrency", risk_level=risk))]
        if broken == "planning":
            responses[-1:] = [reply({}), reply({})]
    responses += [TimeoutError()]
    monkeypatch.setattr(inference, "complete", Mock(side_effect=responses))
    return graph.graph.invoke({"thread_id": "run"}, config=graph.config_for("run"))


@pytest.mark.parametrize("severity,confidence,risk,expected", [
    ("low", 0.9, "low", "reported"), ("low", 0.5, "low", "pending_approval"),
    ("high", 1, "low", "pending_approval"), ("medium", 1, "low", "pending_approval"),
    ("low", 1, "high", "pending_approval"), ("low", 1, "medium", "pending_approval"),
])
def test_routes(store, monkeypatch, severity, confidence, risk, expected):
    result = simulate(monkeypatch, severity, confidence, risk)
    assert store["incident_log"][0]["status"] == result["status"] == expected
    assert len(store["incident_reports"]) == int(expected == "reported")


@pytest.mark.parametrize("stage", ["detective", "planning"])
def test_failed_ai_stops(store, monkeypatch, stage):
    assert simulate(monkeypatch, broken=stage)["status"] == stage + "_failed"
    assert store["incident_log"][0]["status"] == stage + "_failed"
    assert not store["incident_reports"]


def test_slack_timeout_and_resume_once(store, client, monkeypatch):
    post = Mock(side_effect=requests.Timeout())
    monkeypatch.setenv("ENABLE_SLACK", "true")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/" + "services/demo/demo/demo")
    monkeypatch.setattr(requests, "post", post)
    result = simulate(monkeypatch, risk="high")
    assert result["status"] == "pending_approval"
    response = client.post(f"/incidents/{result['id']}/approve")
    assert response.status_code == 200
    assert post.call_count == 1
    assert "timeout" in post.call_args.kwargs
    assert "AI summary unavailable" in store["incident_reports"][0]["additional_notes"]


@pytest.mark.parametrize("decision,expected", [("approve", "reported"), ("reject", "rejected")])
def test_lost_checkpoint_and_double_click(client, pending, store, decision, expected):
    url = "/incidents/42/" + decision
    assert client.post(url).status_code == 200
    assert pending["status"] == expected
    assert client.post(url).status_code == 409
    assert len(store["incident_reports"]) == int(expected == "reported")


def test_concurrent_opposite_decisions(client, pending, store):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda d: client.post("/incidents/42/" + d).status_code,
                                ["approve", "reject"]))
    assert sorted(results) == [200, 409]
    assert len(store["incident_reports"]) == int(pending["status"] == "reported")


def test_recovery_does_not_alert_or_duplicate(store, pending, monkeypatch):
    monkeypatch.setattr(requests, "post", Mock())
    graph.recover()
    assert pending["status"] == "pending_approval"
    pending["status"] = "approved_resolved"
    store["incident_reports"].append({"incident_id": 42})
    graph.recover()
    graph.recover()
    assert pending["status"] == "reported"
    assert len(store["incident_reports"]) == 1
    requests.post.assert_not_called()


def test_failed_report_storage_is_recoverable(client, pending, monkeypatch, store):
    with monkeypatch.context() as mp:
        mp.setattr(report_agent, "db", Mock(side_effect=TimeoutError()))
        assert client.post("/incidents/42/approve").status_code == 202
    assert pending["status"] == "approved_resolved"
    graph.recover()
    assert pending["status"] == "reported"
    assert len(store["incident_reports"]) == 1


def test_stale_snapshot(client, pending):
    graph.graph.invoke(graph.from_row(pending), config=graph.config_for(pending["thread_id"]))
    pending["fix_plan"] = "Updated"
    assert client.post("/incidents/42/approve").status_code == 409


def test_stale_dashboard_after_restart(client, pending):
    version = review_version(pending)
    pending["fix_plan"] = "Unexpected new plan"
    assert client.post("/incidents/42/approve", headers={"X-Plan-Version": version}).status_code == 409
    assert pending["status"] == "pending_approval"


def test_disruptive_plan_requires_review(store, pending, monkeypatch):
    from agents import planning_agent
    pending.update(status="analyzed", confidence=1, severity="low")
    plan = FixPlan(fix_description="Restart server", reasoning="Test", risk_level="low")
    monkeypatch.setattr(planning_agent, "infer", lambda *args: plan)
    assert planning_agent.planning_node(pending)["risk_level"] == "medium"


def test_real_tool_message(monkeypatch):
    from groq.types.chat.chat_completion_message_tool_call import ChatCompletionMessageToolCall
    call = ChatCompletionMessageToolCall(id="call_1", type="function",
        function={"name": "history", "arguments": '{"query":"cpu"}'})
    tool = Mock(return_value="Observed")
    complete = Mock(side_effect=[SimpleNamespace(content=None, tool_calls=[call]), reply(None),
        reply(dict(fix_description="Inspect", reasoning="Check evidence", risk_level="low"))])
    monkeypatch.setattr(inference, "complete", complete)
    result = inference.infer(FixPlan, "Investigate", {}, [{"type": "function"}], {"history": tool})
    tool.assert_called_once_with(query="cpu")
    assert result.risk_level == "low"
    assert any(m.get("tool_call_id") == "call_1" for m in complete.call_args.args[0])


def test_db_conflict(store, pending):
    with pytest.raises(runtime.StateConflict):
        runtime.transition(dict(pending, thread_id="unrelated"), "rejected")
    assert pending["status"] == "pending_approval"


def test_insert_failure_aborts(store, monkeypatch):
    monkeypatch.setattr(monitoring_agent, "db", Mock(side_effect=TimeoutError()))
    with pytest.raises(TimeoutError):
        simulate(monkeypatch)
    inference.complete.assert_not_called()


def test_duplicate_id_retry(store, monkeypatch):
    original = monitoring_agent.db()
    failure = APIError(dict(message="duplicate", code="23505", hint=None, details=None))
    monkeypatch.setattr(monitoring_agent, "db", Mock(side_effect=[failure, original]))
    assert monitoring_agent.monitoring_node({"thread_id": "abc"})["status"] == "detected"
    assert len(store["incident_log"]) == 1


@pytest.mark.parametrize("score", [-1, 1.1, True, "maybe", "NaN"])
def test_confidence(score):
    with pytest.raises(ValidationError):
        RootCauseAnalysis(root_cause="cause", confidence=score, explanation="reason")


def test_retry_invalid_json(monkeypatch):
    valid = reply(dict(fix_description="Test", reasoning="Safe", risk_level=" LOW "))
    complete = Mock(side_effect=[reply({}), valid])
    monkeypatch.setattr(inference, "complete", complete)
    assert inference.infer(FixPlan, "Plan", {}).risk_level == "low"
    assert complete.call_count == 2


def test_retrieval_optional(monkeypatch):
    monkeypatch.setenv("ENABLE_HISTORY", "true")
    monkeypatch.setattr(history, "collection", Mock(side_effect=TimeoutError()))
    assert "No matching" in history.lookup("example")
    history.remember(1, None)
    assert "unverified" in check_rollback_availability()
    assert "unknown" in check_recent_deployments()


def test_bad_tool():
    call = SimpleNamespace(function=SimpleNamespace(name="no_such_tool", arguments="{}"))
    assert "unavailable" in inference.invoke_tool(call, {})


def test_status_codes(client, pending, monkeypatch):
    assert client.get("/healthz").status_code == 200
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert client.get("/readyz").status_code == 503
    assert client.get("/incidents/9").status_code == 404
    assert client.post("/incidents/9/reject").status_code == 404
    assert client.post("/incidents", json={"id": 2}).status_code == 422
    monkeypatch.setenv("OPERATOR_TOKEN", "test-only")
    assert client.post("/incidents/42/approve").status_code == 403
    assert client.post("/incidents/42/reject", headers={"X-Operator-Token": "test-only"}).status_code == 200


def test_outage_redaction(client, monkeypatch):
    monkeypatch.setattr(main, "db", Mock(side_effect=RuntimeError("private-provider-body")))
    response = client.get("/incidents")
    assert response.status_code == 503
    assert "private-provider-body" not in response.text


def test_public_defaults(client, pending, monkeypatch):
    monkeypatch.delenv("ALLOW_DEMO_WRITES")
    monkeypatch.delenv("ENABLE_SLACK", raising=False)
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/" + "services/demo/demo/demo")
    from agents.notifications import slack_url
    assert slack_url() is None
    assert client.get("/incidents").status_code == 200
    assert client.post("/incidents/42/approve").status_code == 403
    assert pending["status"] == "pending_approval"
