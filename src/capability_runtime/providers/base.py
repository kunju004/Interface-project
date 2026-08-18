from __future__ import annotations

from typing import Any, Protocol

from ..models import ActionDecision, GoalRequest, Observation, RecordedStep


class DecisionProvider(Protocol):
    name: str
    model: str | None

    async def decide(
        self,
        request: GoalRequest,
        invocation_inputs: dict[str, Any],
        observation: Observation,
        history: list[RecordedStep],
        outputs: dict[str, Any],
    ) -> ActionDecision: ...
