from __future__ import annotations

from typing import Any

from ..models import ActionDecision, DecisionKind, GoalRequest, Observation, RecordedStep


class ScriptedDecisionProvider:
    """Deterministic test double. It is never represented as a genuine LLM run."""

    name = "scripted-test-double"
    model = None

    @staticmethod
    def _find(observation: Observation, *needles: str, role: str | None = None):
        lowered = [needle.lower() for needle in needles]
        for control in observation.controls:
            if role and control.role != role:
                continue
            if any(needle in control.semantic_name.lower() for needle in lowered):
                return control
        return None

    async def decide(
        self,
        request: GoalRequest,
        invocation_inputs: dict[str, Any],
        observation: Observation,
        history: list[RecordedStep],
        outputs: dict[str, Any],
    ) -> ActionDecision:
        text = observation.visible_text.lower()
        if "manual identity review required" in text:
            return ActionDecision(
                kind=DecisionKind.ESCALATE,
                reason="The surface explicitly requires a human identity review.",
                escalation_reason="manual identity review required",
            )
        if "permission denied" in text:
            return ActionDecision(
                kind=DecisionKind.ESCALATE,
                reason="The current operator lacks permission.",
                escalation_reason="permission denied",
            )
        if "temporary host delay" in text:
            return ActionDecision(
                kind=DecisionKind.WAIT,
                reason="Wait for the declared transient host retry.",
                wait_ms=1_100,
            )

        if "member lookup" in text:
            field = self._find(observation, "member number", "member id", role="textbox")
            if field and not (field.value or "").strip():
                return ActionDecision(
                    kind=DecisionKind.FILL, element_ref=field.ref, input_name="member_id",
                    reason="Populate the member lookup field from the invocation contract.",
                )
            button = self._find(observation, "search", "find member", role="button")
            if button:
                return ActionDecision(
                    kind=DecisionKind.CLICK, element_ref=button.ref,
                    reason="Submit the member lookup.",
                )

        if "member detail" in text:
            button = self._find(observation, "open sub-account", "add share account", role="button")
            if button:
                return ActionDecision(
                    kind=DecisionKind.CLICK, element_ref=button.ref,
                    reason="Open the reversible account preparation form.",
                )

        if "open new sub-account" in text or "add member share" in text:
            account_type = self._find(observation, "account type", "share type", role="combobox")
            if account_type and (account_type.value or "").strip() in {"", "-- Select --"}:
                return ActionDecision(
                    kind=DecisionKind.SELECT, element_ref=account_type.ref, input_name="account_type",
                    reason="Choose the contracted account type.",
                )
            nickname = self._find(observation, "account nickname", "display name", role="textbox")
            if nickname and not (nickname.value or "").strip():
                return ActionDecision(
                    kind=DecisionKind.FILL, element_ref=nickname.ref, input_name="nickname",
                    reason="Populate the account nickname from the invocation contract.",
                )
            deposit = self._find(observation, "opening deposit", "opening amount", role="textbox")
            if deposit and (deposit.value or "").strip() in {"", "0", "0.00"}:
                return ActionDecision(
                    kind=DecisionKind.FILL, element_ref=deposit.ref, input_name="opening_deposit",
                    reason="Populate the opening amount from the invocation contract.",
                )
            button = self._find(observation, "review account", "preview request", role="button")
            if button:
                return ActionDecision(
                    kind=DecisionKind.CLICK, element_ref=button.ref,
                    reason="Reach the non-mutating review screen.",
                )

        if "review new sub-account" in text or "verify new share" in text:
            reference = self._find(observation, "review reference", "request reference", role="textbox")
            if reference and "review_reference" not in outputs:
                return ActionDecision(
                    kind=DecisionKind.EXTRACT, element_ref=reference.ref,
                    output_name="review_reference",
                    reason="Extract the declared review reference output.",
                )
            return ActionDecision(
                kind=DecisionKind.FINISH,
                success_ref=reference.ref if reference else None,
                success_text=None if reference else "Review New Sub-Account|Verify New Share",
                reason="The review checkpoint is visible and the irreversible commit was not invoked.",
            )

        return ActionDecision(
            kind=DecisionKind.ESCALATE,
            reason="No safe scripted action matches this state.",
            escalation_reason="unrecognized state in offline test double",
        )
