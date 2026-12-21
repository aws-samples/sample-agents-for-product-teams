"""The Asana receiver passes the acting user, not the bot, to the allowlist."""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PERSON = "1111"
BOT = "9999"
FIELD = "555"


@pytest.fixture
def mods(monkeypatch):
    monkeypatch.setenv("BEDROCK_GUARDRAIL_ID", "gr-test")
    monkeypatch.setenv("ASSIGNMENTS_TABLE", "t")
    monkeypatch.setenv("WORKITEMS_BOT_GID", BOT)
    monkeypatch.setenv("AGENT_FIELD_GID", FIELD)
    with patch("boto3.resource"), patch("boto3.client"):
        for name in ("router", "guardrail", "reply", "asana_webhook"):
            sys.modules.pop(name, None)
        import asana_webhook
        import router
    yield asana_webhook, router


TASK = {
    "name": "t",
    "assignee": {"gid": BOT},
    "custom_fields": [{"gid": FIELD, "enum_value": {"name": "Workitems"}}],
}
AGENT = {"agent_id": "workitems", "authorization": {"users": [PERSON]}}


def _run(webhook, fn, event):
    with (
        patch.object(webhook, "get_task", return_value=TASK),
        patch.object(webhook, "dispatch") as mock_dispatch,
    ):
        fn(event, {})
    return mock_dispatch


@pytest.mark.parametrize("fn_name", ["process_assignment", "process_custom_field"])
def test_sender_is_the_acting_user(mods, fn_name):
    webhook, router = mods
    event = {"resource": {"gid": "42"}, "user": {"gid": PERSON}}
    mock_dispatch = _run(webhook, getattr(webhook, fn_name), event)
    mock_dispatch.assert_called_once()
    sender = mock_dispatch.call_args.kwargs["sender"]
    assert sender == PERSON
    assert router.check_authorization(AGENT, sender, "asana") is True


@pytest.mark.parametrize("fn_name", ["process_assignment", "process_custom_field"])
def test_bot_or_constant_sender_no_longer_authorizes(mods, fn_name):
    webhook, router = mods
    # An allowlist that holds the bot GID and the old constant must not help
    # a person who is not on it.
    agent = {"agent_id": "workitems", "authorization": {"users": [BOT, "asana_rule"]}}
    event = {"resource": {"gid": "42"}, "user": {"gid": "2222"}}
    mock_dispatch = _run(webhook, getattr(webhook, fn_name), event)
    sender = mock_dispatch.call_args.kwargs["sender"]
    assert sender == "2222"
    assert router.check_authorization(agent, sender, "asana") is False


@pytest.mark.parametrize("fn_name", ["process_assignment", "process_custom_field"])
@pytest.mark.parametrize(
    "user", [None, {}, {"gid": ""}, {"gid": "  "}, {"gid": 5}, "1111"]
)
def test_missing_actor_fails_closed(mods, fn_name, user):
    webhook, _ = mods
    event = {"resource": {"gid": "42"}}
    if user is not None:
        event["user"] = user
    mock_dispatch = _run(webhook, getattr(webhook, fn_name), event)
    mock_dispatch.assert_not_called()
