"""The router keeps project text out of logs, the table and error replies."""

import hashlib
import json
import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REGISTRY = {
    "agents": {
        "workitems": {
            "runtime_arn": "arn:aws:bedrock-agentcore:us-west-2:123:runtime/wi",
            "authorization": {"users": ["alice"]},
            "limits": {"max_concurrent": 5},
        }
    }
}

SECRET_TEXT = "customer-secret-text"


@pytest.fixture
def router(monkeypatch):
    monkeypatch.setenv("BEDROCK_GUARDRAIL_ID", "gr-test")
    monkeypatch.setenv("ASSIGNMENTS_TABLE", "t")
    with patch("boto3.resource"), patch("boto3.client"):
        for name in ("router", "guardrail", "reply"):
            sys.modules.pop(name, None)
        import router as router_mod
    router_mod._registry_cache = REGISTRY
    router_mod.assignments_table = MagicMock()
    router_mod.assignments_table.query.return_value = {"Count": 0}
    yield router_mod


def _event():
    return {
        "source": "github",
        "trigger_type": "comment_mention",
        "body": f"@workitems {SECRET_TEXT} " + "x" * 500,
        "sender": "alice",
        "context": {
            "repo": "acme/web",
            "issue_number": "7",
            "issue_body": SECRET_TEXT,
            "issue_comments": SECRET_TEXT,
            "task_notes": SECRET_TEXT,
        },
    }


def _passed():
    return patch(
        "guardrail.check_prompt", return_value=MagicMock(outcome="passed", reason="")
    )


def test_event_text_is_not_logged(router, caplog):
    with caplog.at_level(logging.INFO), _passed(), patch.object(router, "invoke_agent"):
        router.handler(_event(), None)
    assert SECRET_TEXT not in caplog.text
    assert "acme/web" in caplog.text


def test_row_stores_excerpt_hash_and_ids_only(router):
    with _passed(), patch.object(router, "invoke_agent") as mock_invoke:
        router.handler(_event(), None)
    item = router.assignments_table.put_item.call_args.kwargs["Item"]
    full_instruction = _event()["body"].split("@workitems", 1)[1].strip()
    assert len(item["instruction"]) == router.INSTRUCTION_EXCERPT_CHARS
    assert (
        item["instruction_sha256"]
        == hashlib.sha256(full_instruction.encode()).hexdigest()
    )
    assert item["source_context"] == {"repo": "acme/web", "issue_number": "7"}
    # The agent still receives the full text.
    assert mock_invoke.call_args.args[1] == full_instruction
    assert SECRET_TEXT in mock_invoke.call_args.args[3]["issue_body"]


def test_invoke_failure_returns_generic_error(router):
    err = RuntimeError("secret internal detail arn:aws:iam::123:role/x")
    with _passed(), patch.object(router, "invoke_agent", side_effect=err):
        resp = router.handler(_event(), None)
    assert resp["statusCode"] == 500
    assert "secret internal detail" not in resp["body"]
    assert "assignment" in json.loads(resp["body"])["error"]
    summary = str(router.assignments_table.update_item.call_args)
    assert "secret internal detail" not in summary
    assert "RuntimeError" in summary
