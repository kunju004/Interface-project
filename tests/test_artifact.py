from pathlib import Path

import pytest

from capability_runtime.artifact_io import load_artifact
from capability_runtime.models import ActionKind


ARTIFACT = Path("evidence/example-capability.yaml")


def test_artifact_is_sealed_typed_and_parameterized() -> None:
    artifact = load_artifact(ARTIFACT)
    assert artifact.verify_digest()
    assert artifact.schema_version == "1.0"
    assert artifact.steps
    assert all(step.action in artifact.safety.allowed_actions for step in artifact.steps)
    assert any(step.value_template == "{{member_id}}" for step in artifact.steps)
    assert any(step.action == ActionKind.EXTRACT for step in artifact.steps)
    serialized = ARTIFACT.read_text(encoding="utf-8")
    assert "12345" not in serialized
    assert "Rainy Day" not in serialized
    assert "Confirm and Create" not in [
        step.target.semantic_name for step in artifact.steps if step.target
    ]


def test_artifact_digest_detects_tampering() -> None:
    artifact = load_artifact(ARTIFACT)
    artifact.capability.description += " tampered"
    assert not artifact.verify_digest()


def test_load_rejects_bad_digest(tmp_path: Path) -> None:
    text = ARTIFACT.read_text(encoding="utf-8").replace(
        "Prepare sub-account and reach review", "Changed title", 1
    )
    path = tmp_path / "tampered.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="digest verification failed"):
        load_artifact(path)
