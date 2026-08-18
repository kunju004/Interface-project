from __future__ import annotations

from typing import Any

from .models import OutcomeRule
from .surface.playwright_surface import PlaywrightSurface


async def match_outcome(
    surface: PlaywrightSurface,
    rules: list[OutcomeRule],
    inputs: dict[str, Any],
) -> tuple[OutcomeRule | None, list[str]]:
    for rule in rules:
        observations: list[str] = []
        matched = True
        for condition in rule.when:
            ok, observed = await surface.check_condition(condition, inputs)
            observations.append(observed)
            if not ok:
                matched = False
                break
        if matched:
            return rule, observations
    return None, []
