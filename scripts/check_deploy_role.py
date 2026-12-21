"""Offline checks for the GitHub Actions deploy role guidance. No AWS calls.

Fails when:
  * infra/deploy-role/trust-policy.json admits anything other than the main
    branch of one repo (pull_request, wildcards, other branches), or drops the
    audience condition;
  * infra/deploy-role/deploy-policy.json grants Action "*", a service-wide
    wildcard such as "iam:*", or an Allow statement with Resource "*" for an
    action outside a short list that has no resource-level support;
  * any skill, doc or script attaches the AdministratorAccess managed policy or
    writes a pull_request or wildcard OIDC subject;
  * a workflow that assumes an AWS role runs on a trigger whose OIDC subject is
    not the default branch (pull_request, pull_request_target,
    pull_request_review, pull_request_review_comment).

Usage: python scripts/check_deploy_role.py   (needs PyYAML for the workflow check)
"""

import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = {
    "${ACCOUNT_ID}": "111122223333",
    "${AWS_REGION}": "us-west-2",
    "${GH_OWNER}": "example-org",
    "${GH_REPO}": "example-repo",
}
AUD = "token.actions.githubusercontent.com:aud"
SUB = "token.actions.githubusercontent.com:sub"
# Actions that do not support resource-level permissions, so "*" is expected.
WILDCARD_RESOURCE_OK = {
    "ecr:GetAuthorizationToken",
    "inspector-scan:ScanSbom",
    "bedrock-agentcore:ListAgentRuntimes",
}
BAD_SUBJECT_TRIGGERS = {
    "pull_request",
    "pull_request_target",
    "pull_request_review",
    "pull_request_review_comment",
}
TEXT_GLOBS = ("*.md", "*.json", "*.yml", "*.yaml", "*.sh", "*.py", "*.tpl")
SKIP = {ROOT / "scripts" / "check_deploy_role.py"}

errors: list[str] = []


def fail(msg: str) -> None:
    errors.append(msg)


def render(path: Path) -> dict:
    text = path.read_text()
    for key, value in SAMPLE.items():
        text = text.replace(key, value)
    return json.loads(text)


def as_list(value):
    return value if isinstance(value, list) else [value]


def check_trust() -> None:
    doc = render(ROOT / "infra/deploy-role/trust-policy.json")
    for st in doc["Statement"]:
        cond = st.get("Condition", {})
        if set(cond) != {"StringEquals"}:
            fail(f"trust: only StringEquals is allowed, found {sorted(cond)}")
            continue
        eq = cond["StringEquals"]
        if eq.get(AUD) != "sts.amazonaws.com":
            fail("trust: aud must be exactly sts.amazonaws.com")
        subs = as_list(eq.get(SUB, []))
        if subs != ["repo:example-org/example-repo:ref:refs/heads/main"]:
            fail(
                f"trust: sub must be exactly the main branch of one repo, found {subs}"
            )


def policy_errors(doc: dict) -> list[str]:
    """Return problems found in a rendered deploy policy (sample values filled in)."""
    found = []
    for st in doc["Statement"]:
        sid = st.get("Sid", "?")
        if st["Effect"] != "Allow":
            continue
        actions = as_list(st["Action"])
        for action in actions:
            if action == "*" or action.endswith(":*"):
                found.append(f"policy {sid}: wildcard action {action}")
            if "*" in as_list(st["Resource"]) and action not in WILDCARD_RESOURCE_OK:
                found.append(f"policy {sid}: {action} must not use Resource *")
        for res in as_list(st["Resource"]):
            if res == "*":
                continue
            parts = res.split(":", 5)
            if len(parts) < 6 or parts[0] != "arn":
                found.append(f"policy {sid}: malformed resource {res}")
                continue
            _, _, service, region, account, name = parts
            if account != SAMPLE["${ACCOUNT_ID}"]:
                found.append(
                    f"policy {sid}: account must be the deployer's, found {res}"
                )
            if region != ("" if service == "iam" else SAMPLE["${AWS_REGION}"]):
                found.append(
                    f"policy {sid}: region must be the deployer's, found {res}"
                )
            if service == "iam" and not re.fullmatch(
                r"role/(?=.*[A-Za-z0-9])[^/]+", name
            ):
                found.append(
                    f"policy {sid}: role name must not be only a wildcard, found {res}"
                )
        if "iam:PassRole" in actions:
            cond = st.get("Condition", {}).get("StringEquals", {})
            if cond.get("iam:PassedToService") != "bedrock-agentcore.amazonaws.com":
                found.append(
                    f"policy {sid}: iam:PassRole needs an iam:PassedToService condition"
                )
    return found


def check_policy() -> None:
    for e in policy_errors(render(ROOT / "infra/deploy-role/deploy-policy.json")):
        fail(e)


def check_text() -> None:
    patterns = {
        "AdministratorAccess managed policy": re.compile(r"policy/AdministratorAccess"),
        "pull_request OIDC subject": re.compile(r"repo:[^\s\"'`]*:pull_request"),
        "wildcard OIDC subject": re.compile(r"\"repo:[^\"\s]*\*[^\"]*\""),
    }
    files = {p for g in TEXT_GLOBS for p in ROOT.rglob(g) if ".git" not in p.parts}
    for path in sorted(files - SKIP):
        text = path.read_text(errors="ignore")
        for label, rx in patterns.items():
            for m in rx.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                fail(f"{path.relative_to(ROOT)}:{line}: {label}")


def check_workflows() -> None:
    for path in sorted((ROOT / ".github/workflows").glob("*.y*ml")):
        text = path.read_text()
        if "role-to-assume" not in text:
            continue
        doc = yaml.safe_load(text)
        triggers = doc.get(True, doc.get("on", {}))  # YAML 1.1 parses `on` as True
        names = set(triggers) if isinstance(triggers, dict) else set(as_list(triggers))
        bad = names & BAD_SUBJECT_TRIGGERS
        if bad:
            fail(f"{path.relative_to(ROOT)}: assumes an AWS role on {sorted(bad)}")


def main() -> int:
    check_trust()
    check_policy()
    check_text()
    check_workflows()
    for e in errors:
        print(f"FAIL {e}")
    print("deploy-role checks:", "FAILED" if errors else "ok")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
