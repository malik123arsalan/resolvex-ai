from unittest.mock import Mock

import pytest
import requests

from agents import notifications


@pytest.fixture
def hook(monkeypatch):
    monkeypatch.setenv("ENABLE_SLACK", "true")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/" + "services/demo/demo/demo")
    monkeypatch.setattr(notifications.time, "sleep", Mock())
    post = Mock(return_value=Mock(status_code=200, text="ok"))
    monkeypatch.setattr(requests, "post", post)
    return post


case = {"id": 42, "risk_level": "high", "fix_plan": "Private detail"}


def test_notification_redacts_details(hook):
    assert notifications.alert(case)
    args = hook.call_args.kwargs
    assert "Private detail" not in str(args["json"])
    assert args["allow_redirects"] is False
    assert args["timeout"] == (3, 5)


@pytest.mark.parametrize("url", ["", "http://example.invalid", "https://hooks.slack.com.example.invalid/services/a/b/c",
                                  "https://example.invalid/services/a/b/c"])
def test_invalid_destination(hook, monkeypatch, url):
    monkeypatch.setenv("SLACK_WEBHOOK_URL", url)
    assert not notifications.alert(case)
    hook.assert_not_called()


def test_accepted_retry_after(hook):
    hook.side_effect = [Mock(status_code=429, headers={"Retry-After": "2"}), Mock(status_code=200, text="ok")]
    assert notifications.alert(case)
    assert hook.call_count == 2
    notifications.time.sleep.assert_called_once_with(2)


@pytest.mark.parametrize("response", [Mock(status_code=429, headers={"Retry-After": "300"}),
                                     Mock(status_code=200, text="unexpected"), Mock(status_code=403),
                                     requests.Timeout("private response")])
def test_no_ambiguous_retry(hook, response, caplog):
    hook.side_effect = [response]
    assert not notifications.alert(case)
    assert hook.call_count == 1
    assert "private response" not in caplog.text
