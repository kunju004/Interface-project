from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Annotated

import typer
import uvicorn
import yaml
from rich.console import Console
from rich.table import Table

from .artifact_io import load_artifact, load_goal_request, save_artifact
from .discovery import DiscoveryRunner
from .models import ApprovalState, ResultStatus
from .providers import GeminiDecisionProvider, OpenAIDecisionProvider, ScriptedDecisionProvider
from .replay import ReplayRunner

app = typer.Typer(no_args_is_help=True, help="Discover and replay policy-checked UI capabilities.")
console = Console()


def parse_inputs(items: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise typer.BadParameter(f"input must be NAME=VALUE: {item!r}")
        name, value = item.split("=", 1)
        if not name:
            raise typer.BadParameter("input name cannot be empty")
        result[name] = value
    return result


def show_result(result) -> None:
    table = Table(title=f"Run {result.run_id}")
    table.add_column("Field")
    table.add_column("Value")
    table.add_row("status", result.status.value)
    table.add_row("outcome", result.outcome_code or "-")
    table.add_row("steps", str(result.metrics.steps_attempted))
    table.add_row("model calls", str(result.metrics.model_calls))
    table.add_row("duration", f"{result.metrics.duration_ms} ms")
    table.add_row("result", result.evidence.result_path or "-")
    if result.evidence.artifact_path:
        table.add_row("artifact", result.evidence.artifact_path)
    if result.failure:
        table.add_row("failure", f"{result.failure.category.value}: {result.failure.message}")
    if result.outputs:
        table.add_row("outputs", str(result.outputs))
    console.print(table)


@app.command("demo-app")
def demo_app(
    host: str = typer.Option("127.0.0.1"),
    port: int = typer.Option(8765),
) -> None:
    """Run the intentionally legacy local target application."""
    uvicorn.run("demo_app.app:app", host=host, port=port, reload=False)


@app.command()
def discover(
    request: Path = typer.Option(Path("examples/open_subaccount.request.yaml"), exists=True),
    artifact: Path = typer.Option(Path("artifacts/open-subaccount.yaml")),
    evidence_dir: Path = typer.Option(Path("evidence")),
    provider: str = typer.Option("gemini", help="gemini, openai, or scripted"),
    model: str = typer.Option(None, help="Model override; provider-specific environment default is used otherwise"),
    input_value: Annotated[list[str], typer.Option("--input", "-i")] = [],
    headless: bool = typer.Option(True, "--headless/--headed"),
    handoff: str = typer.Option("disabled", help="manual, auto, or disabled"),
    console_port: int = typer.Option(7331),
) -> None:
    """Run observe-decide-act discovery and emit a typed capability artifact."""
    request_model = load_goal_request(request)
    inputs = parse_inputs(input_value)
    if provider == "gemini":
        if not os.getenv("GEMINI_API_KEY"):
            raise typer.BadParameter("GEMINI_API_KEY is required for a genuine Gemini discovery run")
        decision_provider = GeminiDecisionProvider(
            model=model or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
        )
    elif provider == "openai":
        if not os.getenv("OPENAI_API_KEY"):
            raise typer.BadParameter("OPENAI_API_KEY is required for a genuine OpenAI discovery run")
        decision_provider = OpenAIDecisionProvider(
            model=model or os.getenv("OPENAI_MODEL", "gpt-5-mini")
        )
    elif provider == "scripted":
        decision_provider = ScriptedDecisionProvider()
        console.print("[yellow]Using the offline scripted test double; this does not satisfy live LLM evidence.[/yellow]")
    else:
        raise typer.BadParameter("provider must be gemini, openai, or scripted")
    result = asyncio.run(
        DiscoveryRunner(
            request=request_model, provider=decision_provider, inputs=inputs,
            artifact_path=artifact, evidence_dir=evidence_dir,
            headless=headless, handoff_mode=handoff, console_port=console_port,
        ).run()
    )
    show_result(result)
    if result.status not in {ResultStatus.SUCCESS, ResultStatus.BUSINESS_OUTCOME}:
        raise typer.Exit(1)


@app.command()
def replay(
    artifact: Path = typer.Argument(..., exists=True),
    evidence_dir: Path = typer.Option(Path("evidence")),
    input_value: Annotated[list[str], typer.Option("--input", "-i")] = [],
    headless: bool = typer.Option(True, "--headless/--headed"),
    handoff: str = typer.Option("disabled", help="manual, auto, or disabled"),
    console_port: int = typer.Option(7331),
) -> None:
    """Replay a saved artifact with no LLM in the decision loop."""
    artifact_model = load_artifact(artifact)
    result = asyncio.run(
        ReplayRunner(
            artifact=artifact_model, inputs=parse_inputs(input_value),
            evidence_dir=evidence_dir, headless=headless,
            handoff_mode=handoff, console_port=console_port,
        ).run()
    )
    show_result(result)
    if result.status == ResultStatus.FAILURE:
        raise typer.Exit(1)


@app.command()
def validate(artifact: Path = typer.Argument(..., exists=True)) -> None:
    """Validate schema and tamper-evident digest."""
    model = load_artifact(artifact)
    console.print(f"[green]valid[/green] {model.capability.id} digest={model.artifact_digest}")


@app.command()
def approve(artifact: Path = typer.Argument(..., exists=True)) -> None:
    """Promote a reviewed artifact from draft to approved and reseal it."""
    model = load_artifact(artifact)
    model.capability.approval_state = ApprovalState.APPROVED
    save_artifact(model, artifact)
    console.print(f"[green]approved[/green] {model.capability.id}")


@app.command()
def catalog(directory: Path = typer.Option(Path("artifacts"))) -> None:
    """List callable artifacts and their typed contracts."""
    table = Table(title="Capability catalog")
    table.add_column("ID")
    table.add_column("Version")
    table.add_column("Approval")
    table.add_column("Inputs")
    table.add_column("Outputs")
    for path in sorted(directory.glob("*.y*ml")):
        model = load_artifact(path)
        table.add_row(
            model.capability.id, model.capability.version,
            model.capability.approval_state.value,
            ", ".join(item.name for item in model.contract.inputs),
            ", ".join(item.name for item in model.contract.outputs),
        )
    console.print(table)


def _wait_for_server(url: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.5) as response:
                if response.status == 200:
                    return
        except Exception:
            time.sleep(0.15)
    raise RuntimeError(f"server did not become ready: {url}")


@app.command()
def demo(
    evidence_dir: Path = typer.Option(Path("evidence/runtime-offline")),
    artifact: Path = typer.Option(Path("artifacts/open-subaccount-offline.yaml")),
) -> None:
    """Generate offline evidence for the complete vertical slice."""
    base_inputs = [
        "tenant=acme",
        "member_id=12345",
        "account_type=Savings",
        "nickname=Rainy Day",
        "opening_deposit=25.00",
    ]
    manifest: list[dict[str, str]] = []

    def input_args(values: list[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            result.extend(["--input", value])
        return result

    def run_case(
        title: str,
        arguments: list[str],
        expected_status: str,
        result_prefix: str,
    ) -> Path:
        console.rule(title)
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "demo_app.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8765",
                "--log-level",
                "warning",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for_server("http://127.0.0.1:8765/health")
            before = set(evidence_dir.glob(f"{result_prefix}-*-result.yaml"))
            with tempfile.TemporaryDirectory(
                prefix="capability-runtime-browser-"
            ) as browser_tmp:
                child_env = dict(os.environ)
                child_env["TMPDIR"] = browser_tmp
                completed = subprocess.run(
                    [sys.executable, "-m", "capability_runtime", *arguments],
                    check=False,
                    timeout=90,
                    env=child_env,
                )
            if completed.returncode != 0:
                raise RuntimeError(
                    f"scenario {title!r} exited with code {completed.returncode}"
                )
            after = set(evidence_dir.glob(f"{result_prefix}-*-result.yaml"))
            created = after - before
            candidates = created or after
            if not candidates:
                raise RuntimeError(f"scenario {title!r} emitted no result file")
            result_file = max(
                candidates, key=lambda item: item.stat().st_mtime_ns
            )
            payload = yaml.safe_load(result_file.read_text(encoding="utf-8"))
            actual_status = payload["status"]
            if actual_status != expected_status:
                raise RuntimeError(
                    f"scenario {title!r} expected {expected_status}, "
                    f"received {actual_status}"
                )
            manifest.append(
                {
                    "scenario": title.lower().replace(" ", "_"),
                    "run_id": payload["run_id"],
                    "status": actual_status,
                    "outcome": payload.get("outcome_code") or "",
                    "log": payload["evidence"]["log_path"],
                    "result": str(result_file),
                }
            )
            return result_file
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
            time.sleep(0.75)

    evidence_dir.mkdir(parents=True, exist_ok=True)
    artifact.parent.mkdir(parents=True, exist_ok=True)
    run_case(
        "Offline discovery test double",
        [
            "discover",
            "--request",
            "examples/open_subaccount.request.yaml",
            "--artifact",
            str(artifact),
            "--evidence-dir",
            str(evidence_dir),
            "--provider",
            "scripted",
            "--handoff",
            "disabled",
            "--headless",
            *input_args(base_inputs),
        ],
        ResultStatus.SUCCESS.value,
        "discover",
    )
    shutil.copy2(artifact, evidence_dir / "example-capability.yaml")

    scenarios = [
        ("Happy replay", base_inputs, "disabled", ResultStatus.SUCCESS.value),
        (
            "Business outcome",
            [*base_inputs[:1], "member_id=00000", *base_inputs[2:]],
            "disabled",
            ResultStatus.BUSINESS_OUTCOME.value,
        ),
        (
            "Recoverable transient",
            [*base_inputs[:1], "member_id=55555", *base_inputs[2:]],
            "disabled",
            ResultStatus.SUCCESS.value,
        ),
        (
            "Same-session handoff",
            [*base_inputs[:1], "member_id=24680", *base_inputs[2:]],
            "auto",
            ResultStatus.SUCCESS.value,
        ),
        (
            "Second tenant variant",
            ["tenant=pine", *base_inputs[1:]],
            "disabled",
            ResultStatus.SUCCESS.value,
        ),
    ]
    for title, values, handoff_mode, expected in scenarios:
        run_case(
            title,
            [
                "replay",
                str(artifact),
                "--evidence-dir",
                str(evidence_dir),
                "--handoff",
                handoff_mode,
                "--headless",
                *input_args(values),
            ],
            expected,
            "replay",
        )

    (evidence_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    (evidence_dir / "OFFLINE_EVIDENCE_NOTICE.md").write_text(
        "# Offline evidence notice\n\n"
        "The discovery logs produced by `capability-runtime demo` use the clearly "
        "labeled `scripted-test-double` provider and **do not** satisfy the "
        "assignment's genuine LLM-run requirement. Replace them by running the "
        "live discovery command in README.md with your own `OPENAI_API_KEY` "
        "before submission. Deterministic replay never invokes a model.\n",
        encoding="utf-8",
    )
    console.print("[green]Offline vertical slice completed.[/green]")
    console.print(
        "[yellow]Run the README live-discovery command with your API key "
        "before submitting.[/yellow]"
    )


if __name__ == "__main__":
    app()
