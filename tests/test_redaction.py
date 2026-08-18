from pathlib import Path

from capability_runtime.artifact_io import load_goal_request
from capability_runtime.redaction import Redactor, redact_outputs_for_persistence


def test_event_redaction_removes_sensitive_invocation_literals() -> None:
    request = load_goal_request(Path("examples/open_subaccount.request.yaml"))
    redactor = Redactor(
        request.contract,
        {
            "tenant": "acme",
            "member_id": "12345",
            "account_type": "Savings",
            "nickname": "Rainy Day",
            "opening_deposit": "25.00",
        },
    )
    payload = redactor.redact(
        {
            "message": "Member 12345, Rainy Day, deposit 25.00, type Savings",
            "authorization": "Authorization: Bearer secret-token",
        }
    )
    rendered = str(payload)
    assert "12345" not in rendered
    assert "Rainy Day" not in rendered
    assert "25.00" not in rendered
    assert "secret-token" not in rendered


def test_sensitive_outputs_are_redacted_only_when_persisted() -> None:
    request = load_goal_request(Path("examples/open_subaccount.request.yaml"))
    persisted = redact_outputs_for_persistence(
        request.contract,
        request.safety,
        {"review_reference": "REV-ABC123"},
    )
    # The demo review reference is internal, not PII/financial/secret.
    assert persisted["review_reference"] == "REV-ABC123"
