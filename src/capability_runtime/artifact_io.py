from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from .models import CapabilityArtifact, GoalRequest, RunResult


def _read(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    return json.loads(text) if path.suffix.lower() == ".json" else yaml.safe_load(text)


def _write(model: BaseModel, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = model.model_dump(mode="json", exclude_none=True)
    if path.suffix.lower() == ".json":
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    else:
        path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")


def load_goal_request(path: Path) -> GoalRequest:
    return GoalRequest.model_validate(_read(path))


def load_artifact(path: Path, verify_digest: bool = True) -> CapabilityArtifact:
    artifact = CapabilityArtifact.model_validate(_read(path))
    if verify_digest and not artifact.verify_digest():
        raise ValueError(f"artifact digest verification failed: {path}")
    return artifact


def save_artifact(artifact: CapabilityArtifact, path: Path) -> None:
    artifact.seal()
    _write(artifact, path)


def save_result(result: RunResult, path: Path) -> None:
    _write(result, path)
