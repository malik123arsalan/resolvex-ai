from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
import supabase
from streamlit.testing.v1 import AppTest

from desk import field, send_decision, stamp, trail


def test_dates_and_markup():
    assert stamp("2026-05-04T19:30:00+05:30") == "04 May 2026, 14:00"
    assert stamp(None) == stamp("invalid") == "Time unavailable"
    assert "<script>" not in field("<script>")
    assert 'aria-current="step"' in trail({"status": "pending_approval"})
    assert "Resolved" in trail({"status": "reported"})


@pytest.mark.parametrize("code,success", [(409, False), (403, False), (500, False),
                                         (202, True), (200, True)])
def test_decision_response(monkeypatch, code, success):
    response = Mock(status_code=code)
    response.json.return_value = {"message": "ok"}
    monkeypatch.setattr(requests, "post", Mock(return_value=response))
    assert send_decision({"id": 1}, "approve")[0] == success


def test_malformed_response_and_timeout(monkeypatch):
    response = Mock(status_code=200)
    response.json.side_effect = ValueError()
    monkeypatch.setattr(requests, "post", Mock(side_effect=[response, requests.Timeout()]))
    for _ in range(2):
        assert not send_decision({"id": 1}, "approve")[0]


def test_dashboard_renders_and_rejects(monkeypatch, pending):
    monkeypatch.setenv("SUPABASE_URL", "https://example.invalid")
    monkeypatch.setenv("SUPABASE_KEY", "offline")
    fake = Mock()
    def table(name):
        obj = Mock()
        data = [pending, dict(pending, id=45, thread_id=None, created_at="invalid")]
        obj.select.return_value.order.return_value.limit.return_value.execute.return_value.data = (
            data if name == "incident_log" else [])
        obj.select.return_value.eq.return_value.order.return_value.range.return_value.execute.return_value.data = data
        return obj
    fake.table.side_effect = table
    monkeypatch.setattr(supabase, "create_client", Mock(return_value=fake))
    response = Mock(status_code=200)
    response.json.return_value = {"message": "Incident rejected"}
    monkeypatch.setattr(requests, "post", Mock(return_value=response))
    dashboard = Path(__file__).resolve().parents[2] / "dashboard.py"
    app = AppTest.from_file(str(dashboard), default_timeout=120).run()
    assert not app.exception
    app.button(key="reject_42").click().run()
    assert not app.exception
    assert "rejected" in app.success[0].value
    app.selectbox(key="queue").select(45).run()
    assert not app.exception
    assert "View only" in app.warning[0].value
