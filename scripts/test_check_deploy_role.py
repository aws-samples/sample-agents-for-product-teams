"""Fixture tests for scripts/check_deploy_role.py. Run: pytest scripts/test_check_deploy_role.py"""

import copy
import importlib.util
from pathlib import Path

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location(
    "check_deploy_role", HERE / "check_deploy_role.py"
)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

ACCOUNT = "111122223333"


def passrole_policy(resource, condition=True):
    st = {
        "Sid": "Pass",
        "Effect": "Allow",
        "Action": "iam:PassRole",
        "Resource": resource,
    }
    if condition:
        st["Condition"] = {
            "StringEquals": {"iam:PassedToService": "bedrock-agentcore.amazonaws.com"}
        }
    return {"Statement": [st]}


def test_shipped_policy_is_clean():
    doc = check.render(check.ROOT / "infra/deploy-role/deploy-policy.json")
    assert check.policy_errors(doc) == []


def test_intended_passrole_pattern_allowed():
    assert (
        check.policy_errors(
            passrole_policy(f"arn:aws:iam::{ACCOUNT}:role/*-agentcore-runtime")
        )
        == []
    )


def test_broken_passrole_resources_fail():
    for resource in [
        "*",
        f"arn:aws:iam::{ACCOUNT}:role/*",
        "arn:aws:iam::*:role/*-agentcore-runtime",
        "arn:aws:iam::*:role/*",
        f"arn:aws:iam::{ACCOUNT}:role/**",
        f"arn:aws:iam::{ACCOUNT}:*",
    ]:
        assert check.policy_errors(passrole_policy(resource)), resource


def test_passrole_without_service_condition_fails():
    doc = passrole_policy(
        f"arn:aws:iam::{ACCOUNT}:role/*-agentcore-runtime", condition=False
    )
    assert check.policy_errors(doc)


def test_account_and_region_wildcards_fail_on_other_services():
    base = {
        "Statement": [
            {"Sid": "E", "Effect": "Allow", "Action": "ecr:PutImage", "Resource": ""}
        ]
    }
    for resource in [
        f"arn:aws:ecr:*:{ACCOUNT}:repository/sdlc-agents/*",
        "arn:aws:ecr:us-west-2:*:repository/sdlc-agents/*",
    ]:
        doc = copy.deepcopy(base)
        doc["Statement"][0]["Resource"] = resource
        assert check.policy_errors(doc), resource
