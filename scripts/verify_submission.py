#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

from capability_runtime.artifact_io import load_artifact


ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "evidence" / "live"


def results(prefix: str) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for path in sorted(LIVE.glob(f"{prefix}-*-result.yaml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        payload["_path"] = str(path.relative_to(ROOT))
        payloads.append(payload)
    return payloads


def read_events(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def fail(message: str) -> None:
    print(f"FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)


def main() -> None:
    artifact_path = LIVE / "example-capability.yaml"
    if not artifact_path.exists():
        fail("evidence/live/example-capability.yaml is missing")
    artifact = load_artifact(artifact_path)
    if artifact.capability.discovery_provider not in {
        "gemini-generate-content",
        "openai-responses",
    }:
        fail("live artifact does not identify a supported genuine model provider")
    if not artifact.capability.discovery_model:
        fail("live artifact has no discovery model provenance")

    discoveries = [
        item
        for item in results("discover")
        if item.get("status") == "success"
        and item.get("metrics", {}).get("model_calls", 0) > 0
        and item.get("capability_id") == artifact.capability.id
    ]
    source_discovery = next(
        (
            item
            for item in discoveries
            if item.get("run_id") == artifact.capability.source_run_id
        ),
        None,
    )
    if source_discovery is None:
        fail(
            "no successful model-backed discovery result matches the artifact source_run_id"
        )

    source_log = LIVE / f"{artifact.capability.source_run_id}.jsonl"
    if not source_log.exists():
        fail("source discovery JSONL log is missing")
    source_events = read_events(source_log)
    source_start = next(
        (event for event in source_events if event.get("event") == "run_started"),
        None,
    )
    if source_start is None:
        fail("source discovery log has no run_started event")
    source_data = source_start.get("data", {})
    if source_data.get("provider") != artifact.capability.discovery_provider:
        fail("discovery log provider does not match artifact provenance")
    if source_data.get("model") != artifact.capability.discovery_model:
        fail("discovery log model does not match artifact provenance")

    replays = [
        item
        for item in results("replay")
        if item.get("status") == "success"
        and item.get("metrics", {}).get("model_calls") == 0
        and item.get("capability_id") == artifact.capability.id
    ]
    if not replays:
        fail("no successful deterministic replay with model_calls == 0")
    replay_result = replays[-1]
    replay_log_value = replay_result.get("evidence", {}).get("log_path")
    if not replay_log_value:
        fail("deterministic replay result has no log_path")
    replay_log = Path(replay_log_value)
    if not replay_log.is_absolute():
        replay_log = ROOT / replay_log
    if not replay_log.exists():
        fail("deterministic replay JSONL log is missing")
    replay_start = next(
        (
            event
            for event in read_events(replay_log)
            if event.get("event") == "run_started"
        ),
        None,
    )
    if replay_start is None:
        fail("deterministic replay log has no run_started event")
    replay_data = replay_start.get("data", {})
    if replay_data.get("llm_decision_calls") != 0:
        fail("replay log does not prove zero LLM decision calls")
    if replay_data.get("artifact_digest") != artifact.artifact_digest:
        fail("replay log artifact digest does not match the submitted capability")

    repo_text = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore")
        for path in ROOT.rglob("*")
        if path.is_file()
        and path.suffix in {".py", ".md", ".yaml", ".yml", ".json", ".jsonl"}
        and ".git" not in path.parts
    )
    common_secret_markers = [
        "sk-" + "proj-",
        "OPENAI_API_KEY=" + "sk-",
        "GEMINI_API_KEY=" + "AIza",
    ]
    leaked = [marker for marker in common_secret_markers if marker in repo_text]
    if leaked:
        fail(f"possible committed secret marker(s): {leaked}")

    print("PASS: genuine discovery evidence, sealed artifact, and no-model replay found")
    print(f"  artifact: {artifact_path.relative_to(ROOT)}")
    print(f"  discovery: {source_discovery['_path']}")
    print(f"  replay: {replay_result['_path']}")


if __name__ == "__main__":
    main()
