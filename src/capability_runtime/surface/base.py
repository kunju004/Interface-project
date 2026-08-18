from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from ..models import ActionDecision, ActionStep, Condition, Observation


class SurfaceError(RuntimeError):
    pass


class LocatorResolutionError(SurfaceError):
    def __init__(self, message: str, attempts=None) -> None:
        super().__init__(message)
        self.attempts = attempts or []


class ComputerSurface(Protocol):
    async def start(self, entrypoint: str) -> None: ...
    async def close(self) -> None: ...
    async def observe(self, sequence: int) -> Observation: ...
    async def execute_decision(
        self, decision: ActionDecision, observation: Observation, invocation_inputs: dict[str, Any]
    ) -> Any: ...
    async def execute_step(self, step: ActionStep, invocation_inputs: dict[str, Any]) -> Any: ...
    async def check_condition(
        self, condition: Condition, invocation_inputs: dict[str, Any]
    ) -> tuple[bool, str]: ...
    async def screenshot(self, path: Path | None = None) -> bytes: ...
    async def start_trace(self) -> None: ...
    async def stop_trace(self, path: Path) -> None: ...
