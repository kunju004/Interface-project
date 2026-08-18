from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Awaitable, Callable, Literal

from .control import ControlLease
from .events import EventLogger
from .models import ControlOwner, InterventionRequest
from .operator_console import OperatorConsole
from .surface.playwright_surface import PlaywrightSurface

AutoOperator = Callable[[PlaywrightSurface], Awaitable[None]]


class HandoffCoordinator:
    def __init__(
        self, *, mode: Literal["manual", "auto", "disabled"], surface: PlaywrightSurface,
        lease: ControlLease, logger: EventLogger, evidence_dir: Path,
        timeout_seconds: int = 300, console_port: int = 7331,
        auto_operator: AutoOperator | None = None,
    ) -> None:
        self.mode = mode
        self.surface = surface
        self.lease = lease
        self.logger = logger
        self.evidence_dir = evidence_dir
        self.timeout_seconds = timeout_seconds
        self.auto_operator = auto_operator
        self.console = OperatorConsole(
            surface=surface, lease=lease, logger=logger, port=console_port
        )

    async def close(self) -> None:
        await self.console.stop()

    async def intervene(
        self, *, run_id: str, capability_id: str, goal: str,
        reason: str, step_id: str | None,
    ) -> tuple[bool, InterventionRequest]:
        screenshot_path = self.evidence_dir / f"{run_id}-intervention.png"
        await self.surface.screenshot(screenshot_path)
        request = InterventionRequest(
            id=f"int-{uuid.uuid4().hex[:10]}", run_id=run_id,
            capability_id=capability_id, goal=goal, step_id=step_id,
            reason=reason, current_url=self.surface.current_url,
            screenshot_path=str(screenshot_path), owner_before=self.lease.owner,
            owner_after=ControlOwner.HUMAN,
        )
        request_path = self.evidence_dir / f"{run_id}-intervention.json"
        request_path.write_text(
            json.dumps(request.model_dump(mode="json"), indent=2) + "\n", encoding="utf-8"
        )
        self.logger.emit(
            "intervention_requested", "automation", intervention_id=request.id,
            step_id=step_id, reason=reason, screenshot_path=str(screenshot_path),
        )
        await self.lease.transfer(
            ControlOwner.AUTOMATION, ControlOwner.HUMAN, "automation", reason
        )

        if self.mode == "disabled":
            self.logger.emit("intervention_unavailable", "system", intervention_id=request.id)
            return False, request

        if self.mode == "auto":
            if not self.auto_operator:
                self.logger.emit("intervention_failed", "demo-operator", reason="no auto operator configured")
                return False, request
            try:
                await self.lease.assert_owner(ControlOwner.HUMAN)
                await self.auto_operator(self.surface)
                self.logger.emit("human_action", "demo-operator", action="auto_operator_sequence")
                await self.lease.transfer(
                    ControlOwner.HUMAN, ControlOwner.AUTOMATION,
                    "demo-operator", "manual condition resolved",
                )
                return True, request
            except Exception as exc:
                self.logger.emit("intervention_failed", "demo-operator", error=str(exc))
                return False, request

        self.console.set_intervention(request)
        await self.console.start()
        self.logger.emit(
            "operator_console_ready", "system", url=self.console.url,
            intervention_id=request.id,
        )
        print(f"Human intervention requested: {reason}")
        print(f"Operator console: {self.console.url}")
        resumed = await self.console.wait_for_resume(self.timeout_seconds)
        if not resumed:
            self.logger.emit(
                "intervention_timed_out", "system", intervention_id=request.id,
                timeout_seconds=self.timeout_seconds,
            )
            return False, request
        await self.lease.transfer(
            ControlOwner.HUMAN, ControlOwner.AUTOMATION,
            "human-operator", "operator signaled resume",
        )
        return True, request


async def complete_manual_review(surface: PlaywrightSurface) -> None:
    await asyncio.sleep(0.1)
    await surface.human_click_text("Complete Manual Review")
