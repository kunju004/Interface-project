from __future__ import annotations

import re
from copy import deepcopy

from .models import (
    ActionDecision,
    ActionKind,
    ActionStep,
    CapabilityArtifact,
    CapabilityMetadata,
    Condition,
    ConditionKind,
    DecisionKind,
    GoalRequest,
    Observation,
    RecordedStep,
    RetryPolicy,
)
from .policy import classify_risk
from .templating import parameter_token

_DECISION_TO_ACTION = {
    DecisionKind.CLICK: ActionKind.CLICK,
    DecisionKind.FILL: ActionKind.FILL,
    DecisionKind.SELECT: ActionKind.SELECT,
    DecisionKind.PRESS: ActionKind.PRESS,
    DecisionKind.WAIT: ActionKind.WAIT,
    DecisionKind.EXTRACT: ActionKind.EXTRACT,
}


def _new_control(before: Observation, after: Observation):
    before_css = {
        candidate.value
        for control in before.controls
        for candidate in control.target.candidates
        if candidate.strategy.value == "css"
    }
    for control in after.controls:
        css_values = {
            candidate.value
            for candidate in control.target.candidates
            if candidate.strategy.value == "css"
        }
        if css_values - before_css:
            return control
    return None


def _heading(snapshot: str) -> str | None:
    for pattern in [r'- heading "([^"]+)"', r"- heading '([^']+)'", r"- heading ([^\n\[]+)"]:
        match = re.search(pattern, snapshot)
        if match:
            return match.group(1).strip()
    return None


def build_action_step(index: int, decision: ActionDecision, before: Observation, after: Observation | None) -> ActionStep:
    action = _DECISION_TO_ACTION[decision.kind]
    control = next((item for item in before.controls if item.ref == decision.element_ref), None)
    target = deepcopy(control.target) if control else None
    value_template = parameter_token(decision.input_name) if decision.input_name else decision.literal_value
    checkpoint: list[Condition] = []

    if action in {ActionKind.FILL, ActionKind.SELECT} and target and value_template:
        checkpoint.append(
            Condition(
                kind=ConditionKind.VALUE_EQUALS, target=deepcopy(target), expected=value_template,
                description="field contains the contracted invocation value",
            )
        )
    elif action == ActionKind.EXTRACT and target:
        checkpoint.append(
            Condition(kind=ConditionKind.VISIBLE, target=deepcopy(target), description="output control remains visible")
        )
    elif after:
        new_control = _new_control(before, after)
        if new_control:
            checkpoint.append(
                Condition(
                    kind=ConditionKind.VISIBLE, target=deepcopy(new_control.target),
                    description=f"next-state control {new_control.semantic_name!r} is visible",
                )
            )
        else:
            heading = _heading(after.aria_snapshot)
            if heading:
                checkpoint.append(
                    Condition(
                        kind=ConditionKind.PAGE_CONTAINS, expected=re.escape(heading),
                        description=f"next-state heading {heading!r} is visible",
                    )
                )

    return ActionStep(
        id=f"step-{index:02d}",
        description=decision.reason,
        action=action,
        target=target,
        value_template=value_template,
        output_name=decision.output_name,
        risk=classify_risk(action, target),
        timeout_ms=(decision.wait_ms or 1_000) if action == ActionKind.WAIT else 10_000,
        retry=RetryPolicy(max_attempts=2, backoff_ms=350),
        checkpoint=checkpoint,
    )


def build_success_condition(
    decision: ActionDecision,
    observation: Observation,
    recorded: list[RecordedStep] | None = None,
) -> list[Condition]:
    control = None
    if decision.success_ref:
        control = next((item for item in observation.controls if item.ref == decision.success_ref), None)

    if control is None and decision.success_text:
        # The model didn't point at a specific element (or the ref no longer
        # resolves). Try to locate the control whose current value matches the
        # terminal text anyway - this is the common case for a readonly input
        # displaying a generated reference/confirmation number. page_contains
        # cannot see this text: an <input>'s value attribute is never part of
        # inner_text(), so falling straight through to page_contains here would
        # produce a success_condition that can never pass on replay.
        needle = decision.success_text.strip().lower()
        control = next(
            (
                item
                for item in observation.controls
                if item.value and needle in item.value.strip().lower()
            ),
            None,
        )

    if control is not None:
        is_value_bearing = control.tag.lower() in {"input", "textarea", "select"} and control.value

        # A value-bearing control is only checked for exact equality when its
        # value was NOT already captured by an earlier extract step. If it was,
        # the value is a declared output whose content is validated by the
        # typed contract/extract step itself and is legitimately expected to
        # differ per invocation (e.g. tenant- or member-derived confirmation
        # references) - the checkpoint should only assert the field is
        # populated, not that it repeats the literal string seen at discovery
        # time. Without this distinction, a correctly-replayed capability that
        # generates a fresh, valid value on each run would be reported as a
        # failure whenever that value differs from the recorded one.
        was_extracted = bool(recorded) and any(
            step.decision.kind == DecisionKind.EXTRACT and step.decision.element_ref == control.ref
            for step in recorded
        )

        if is_value_bearing and was_extracted:
            return [
                Condition(
                    kind=ConditionKind.VALUE_NOT_EMPTY, target=deepcopy(control.target),
                    description="discovery-selected terminal field is populated",
                )
            ]
        if is_value_bearing:
            return [
                Condition(
                    kind=ConditionKind.VALUE_EQUALS,
                    target=deepcopy(control.target),
                    expected=decision.success_text or control.value,
                    description="discovery-selected terminal value is present",
                )
            ]
        return [
            Condition(
                kind=ConditionKind.VISIBLE, target=deepcopy(control.target),
                description="discovery-selected terminal checkpoint is visible",
            )
        ]

    return [
        Condition(
            kind=ConditionKind.PAGE_CONTAINS,
            expected=decision.success_text or "goal complete",
            description="discovery-selected terminal text is present",
        )
    ]


def compile_artifact(
    *, request: GoalRequest, source_run_id: str, provider_name: str,
    provider_model: str | None, recorded: list[RecordedStep],
    finish_decision: ActionDecision, finish_observation: Observation,
) -> CapabilityArtifact:
    artifact = CapabilityArtifact(
        capability=CapabilityMetadata(
            id=request.capability_id, name=request.capability_name,
            description=request.capability_description, source_run_id=source_run_id,
            discovery_provider=provider_name, discovery_model=provider_model,
        ),
        target=request.target, contract=request.contract,
        steps=[item.action for item in recorded if item.action is not None],
        success_condition=build_success_condition(finish_decision, finish_observation, recorded),
        outcomes=request.outcomes, safety=request.safety, compatibility=request.compatibility,
    )
    return artifact.seal()