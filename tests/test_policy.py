from pathlib import Path

import pytest

from capability_runtime.artifact_io import load_goal_request
from capability_runtime.models import (
    ActionKind,
    ControlTarget,
    LocatorCandidate,
    LocatorStrategy,
    RiskClass,
)
from capability_runtime.policy import HumanApprovalRequired, PolicyEngine, PolicyViolation


@pytest.fixture
def policy() -> PolicyEngine:
    request = load_goal_request(Path("examples/open_subaccount.request.yaml"))
    return PolicyEngine(request.safety)


def target(name: str) -> ControlTarget:
    return ControlTarget(
        semantic_name=name,
        candidates=[
            LocatorCandidate(
                strategy=LocatorStrategy.ROLE,
                role="button",
                value=name,
                confidence=1.0,
            )
        ],
    )


def test_blocked_control_is_denied(policy: PolicyEngine) -> None:
    with pytest.raises(PolicyViolation, match="blocked by policy"):
        policy.enforce_action(
            ActionKind.CLICK,
            target("Confirm and Create"),
            "http://127.0.0.1:8765/tenant/acme",
            risk=RiskClass.IRREVERSIBLE,
        )


def test_irreversible_action_requires_human(policy: PolicyEngine) -> None:
    with pytest.raises(HumanApprovalRequired, match="requires human"):
        policy.enforce_action(
            ActionKind.CLICK,
            target("Finalize request"),
            "http://127.0.0.1:8765/tenant/acme",
            risk=RiskClass.IRREVERSIBLE,
        )


def test_origin_and_route_allowlists_are_enforced(policy: PolicyEngine) -> None:
    with pytest.raises(PolicyViolation, match="origin not allowlisted"):
        policy.check_url("https://example.com/tenant/acme")
    with pytest.raises(PolicyViolation, match="path not allowlisted"):
        policy.check_url("http://127.0.0.1:8765/admin")
