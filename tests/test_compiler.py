from capability_runtime.compiler import build_action_step
from capability_runtime.models import (
    ActionDecision,
    ConditionKind,
    ControlTarget,
    DecisionKind,
    LocatorCandidate,
    LocatorStrategy,
    Observation,
    ObservedControl,
)


def observation(sequence: int, value: str) -> Observation:
    target = ControlTarget(
        semantic_name="Member Number",
        candidates=[
            LocatorCandidate(
                strategy=LocatorStrategy.LABEL,
                value="Member Number",
                confidence=0.9,
            )
        ],
    )
    return Observation(
        sequence=sequence,
        url="http://127.0.0.1:8765/tenant/acme",
        title="Member Lookup",
        visible_text="Member Lookup",
        aria_snapshot='- heading "Member Lookup"\n- textbox "Member Number"',
        controls=[
            ObservedControl(
                ref="e1",
                semantic_name="Member Number",
                role="textbox",
                tag="input",
                value=value,
                target=target,
            )
        ],
        screenshot_png=b"png",
        state_fingerprint=f"state-{sequence}",
    )


def test_compiler_parameterizes_inputs_instead_of_recording_values() -> None:
    before = observation(1, "")
    after = observation(2, "12345")
    step = build_action_step(
        1,
        ActionDecision(
            kind=DecisionKind.FILL,
            reason="Populate member lookup.",
            element_ref="e1",
            input_name="member_id",
        ),
        before,
        after,
    )
    assert step.value_template == "{{member_id}}"
    assert step.checkpoint[0].kind == ConditionKind.VALUE_EQUALS
    assert step.checkpoint[0].expected == "{{member_id}}"
