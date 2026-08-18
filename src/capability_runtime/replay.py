from __future__ import annotations

import asyncio
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from .artifact_io import save_result
from .control import ControlLease
from .events import EventLogger
from .handoff import HandoffCoordinator, complete_manual_review
from .models import (
    ActionKind,
    CapabilityArtifact,
    ControlOwner,
    EvidenceRefs,
    FailureCategory,
    FailureDetail,
    OutcomeClass,
    ResultStatus,
    RunMetrics,
    RunResult,
)
from .outcomes import match_outcome
from .policy import HumanApprovalRequired, PolicyEngine, PolicyViolation
from .redaction import Redactor, redact_outputs_for_persistence
from .surface.base import LocatorResolutionError
from .surface.playwright_surface import PlaywrightSurface
from .templating import ContractError, render_template, validate_inputs


class ReplayRunner:
    """Execute a sealed capability artifact without a model in the decision path."""

    def __init__(
        self,
        *,
        artifact: CapabilityArtifact,
        inputs: dict[str, Any],
        evidence_dir: Path,
        headless: bool = True,
        handoff_mode: Literal["manual", "auto", "disabled"] = "disabled",
        console_port: int = 7331,
    ) -> None:
        self.original_artifact = artifact
        self.raw_inputs = inputs
        self.evidence_dir = evidence_dir
        self.headless = headless
        self.handoff_mode = handoff_mode
        self.console_port = console_port

    @staticmethod
    def _specialize(
        artifact: CapabilityArtifact, inputs: dict[str, Any]
    ) -> CapabilityArtifact:
        """Apply a reviewed tenant override without changing the sealed source artifact."""
        runtime = artifact.model_copy(deep=True)
        variant_name = (
            str(inputs.get(runtime.target.variant_input))
            if runtime.target.variant_input
            and runtime.target.variant_input in inputs
            else None
        )
        if variant_name and variant_name in runtime.compatibility.tenant_overrides:
            override = runtime.compatibility.tenant_overrides[variant_name]
            if override.entrypoint_template:
                runtime.target.entrypoint_template = override.entrypoint_template
            for step in runtime.steps:
                if step.id in override.step_targets:
                    step.target = deepcopy(override.step_targets[step.id])
        return runtime

    async def run(self) -> RunResult:
        run_id = (
            "replay-"
            f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-"
            f"{uuid.uuid4().hex[:8]}"
        )
        started = datetime.now(timezone.utc)
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.evidence_dir / f"{run_id}.jsonl"
        trace_path = self.evidence_dir / f"{run_id}-trace.zip"
        result_path = self.evidence_dir / f"{run_id}-result.yaml"

        screenshots: list[str] = []
        outputs: dict[str, Any] = {}
        retries = 0
        attempted = 0
        status = ResultStatus.FAILURE
        outcome_code: str | None = None
        failure: FailureDetail | None = None
        inputs: dict[str, Any] = {}
        artifact = self.original_artifact
        surface = PlaywrightSurface(headless=self.headless)
        logger: EventLogger | None = None
        handoff: HandoffCoordinator | None = None

        async def runtime_outcome(step_id: str | None) -> bool:
            """Resolve one visible runtime outcome within a bounded local budget."""
            nonlocal retries, status, outcome_code, failure
            recovery_attempts: dict[str, int] = {}
            for _ in range(8):
                rule, observed = await match_outcome(surface, artifact.outcomes, inputs)
                if not rule:
                    return True
                assert logger is not None
                logger.emit(
                    "outcome_detected",
                    "automation",
                    step_id=step_id,
                    code=rule.code,
                    classification=rule.classification.value,
                    observed=observed,
                )
                if rule.classification == OutcomeClass.BUSINESS:
                    status = ResultStatus.BUSINESS_OUTCOME
                    outcome_code = rule.code
                    outputs.update(rule.result)
                    return False
                if rule.classification == OutcomeClass.HARD_FAILURE:
                    failure = FailureDetail(
                        category=FailureCategory.SURFACE,
                        message=rule.description,
                        step_id=step_id,
                        observed=" | ".join(observed),
                    )
                    return False
                if rule.classification == OutcomeClass.RECOVERABLE:
                    retry = rule.retry
                    recovery_attempts[rule.code] = (
                        recovery_attempts.get(rule.code, 0) + 1
                    )
                    max_attempts = retry.max_attempts if retry else 2
                    if recovery_attempts[rule.code] > max_attempts:
                        failure = FailureDetail(
                            category=FailureCategory.TIMEOUT,
                            message=(
                                "recoverable condition exhausted its retry budget: "
                                f"{rule.code}"
                            ),
                            step_id=step_id,
                            observed=" | ".join(observed),
                        )
                        return False
                    retries += 1
                    logger.emit(
                        "recovery_wait",
                        "automation",
                        code=rule.code,
                        attempt=recovery_attempts[rule.code],
                        max_attempts=max_attempts,
                    )
                    await asyncio.sleep(
                        (retry.backoff_ms if retry else 500) / 1000
                    )
                    continue
                if rule.classification == OutcomeClass.HUMAN_REQUIRED:
                    assert handoff is not None
                    resolved, _ = await handoff.intervene(
                        run_id=run_id,
                        capability_id=artifact.capability.id,
                        goal=artifact.capability.description,
                        reason=rule.description,
                        step_id=step_id,
                    )
                    if not resolved:
                        status = ResultStatus.ESCALATED
                        outcome_code = rule.code
                        return False
                    continue
            failure = FailureDetail(
                category=FailureCategory.UNKNOWN,
                message="outcome resolution exceeded its bounded loop",
                step_id=step_id,
            )
            return False

        try:
            if not artifact.verify_digest():
                raise ContractError("artifact digest verification failed")
            inputs = validate_inputs(artifact.contract, self.raw_inputs)
            artifact = self._specialize(artifact, inputs)
            redactor = Redactor(artifact.contract, inputs)
            logger = EventLogger(log_path, run_id, redactor)
            policy = PolicyEngine(artifact.safety)
            lease = ControlLease(run_id=run_id, logger=logger)
            handoff = HandoffCoordinator(
                mode=self.handoff_mode,
                surface=surface,
                lease=lease,
                logger=logger,
                evidence_dir=self.evidence_dir,
                console_port=self.console_port,
                auto_operator=complete_manual_review,
            )
            entrypoint = render_template(artifact.target.entrypoint_template, inputs)
            logger.emit(
                "run_started",
                "system",
                mode="deterministic_replay",
                capability_id=artifact.capability.id,
                artifact_digest=artifact.artifact_digest,
                approval_state=artifact.capability.approval_state.value,
                entrypoint=entrypoint,
                llm_decision_calls=0,
            )
            await surface.start(entrypoint)
            await surface.start_trace()
            for url in surface.all_urls:
                policy.check_url(url)

            start_shot = self.evidence_dir / f"{run_id}-start.png"
            await surface.screenshot(start_shot)
            screenshots.append(str(start_shot))

            may_continue = await runtime_outcome(None)
            if may_continue:
                for step in artifact.steps:
                    attempted += 1
                    await lease.assert_owner(ControlOwner.AUTOMATION)
                    for url in surface.all_urls:
                        policy.check_url(url)

                    for precondition in step.preconditions:
                        ok, observed = await surface.check_condition(
                            precondition, inputs
                        )
                        if not ok:
                            failure = FailureDetail(
                                category=FailureCategory.CHECKPOINT,
                                message=f"precondition failed for {step.id}",
                                step_id=step.id,
                                expected=precondition.description,
                                observed=observed,
                            )
                            break
                    if failure:
                        break

                    human_performed_step = False
                    try:
                        policy.enforce_action(
                            step.action,
                            step.target,
                            surface.current_url,
                            risk=step.risk,
                        )
                    except HumanApprovalRequired as exc:
                        assert handoff is not None
                        resolved, _ = await handoff.intervene(
                            run_id=run_id,
                            capability_id=artifact.capability.id,
                            goal=artifact.capability.description,
                            reason=str(exc),
                            step_id=step.id,
                        )
                        if not resolved:
                            status = ResultStatus.ESCALATED
                            outcome_code = "policy_approval_required"
                            break
                        # Conservative contract: the human performs the risky step while
                        # holding the lease; automation never re-issues it after resume.
                        human_performed_step = True

                    logger.emit(
                        "step_started",
                        "human-operator" if human_performed_step else "automation",
                        step_id=step.id,
                        action=step.action.value,
                        target=(
                            step.target.semantic_name if step.target else None
                        ),
                        risk=step.risk.value,
                    )

                    value = None
                    if not human_performed_step:
                        idempotent_retry_actions = {
                            ActionKind.FILL,
                            ActionKind.SELECT,
                            ActionKind.EXTRACT,
                            ActionKind.WAIT,
                        }
                        max_attempts = (
                            step.retry.max_attempts
                            if step.action in idempotent_retry_actions
                            else 1
                        )
                        for attempt in range(1, max_attempts + 1):
                            try:
                                value = await surface.execute_step(step, inputs)
                                break
                            except LocatorResolutionError as exc:
                                if attempt == max_attempts:
                                    raise
                                retries += 1
                                logger.emit(
                                    "step_retry",
                                    "automation",
                                    step_id=step.id,
                                    attempt=attempt,
                                    error=str(exc),
                                )
                                await asyncio.sleep(step.retry.backoff_ms / 1000)

                    if step.action == ActionKind.EXTRACT and step.output_name:
                        outputs[step.output_name] = value
                        logger.emit(
                            "output_extracted",
                            "automation",
                            step_id=step.id,
                            output_name=step.output_name,
                            value=value,
                        )

                    for url in surface.all_urls:
                        policy.check_url(url)
                    if not await runtime_outcome(step.id):
                        break

                    for checkpoint in step.checkpoint:
                        ok, observed = await surface.check_condition(
                            checkpoint, inputs
                        )
                        if not ok:
                            failure = FailureDetail(
                                category=FailureCategory.CHECKPOINT,
                                message=f"checkpoint failed for {step.id}",
                                step_id=step.id,
                                expected=checkpoint.description,
                                observed=observed,
                            )
                            break
                    if failure:
                        break
                    logger.emit(
                        "step_completed",
                        "human-operator" if human_performed_step else "automation",
                        step_id=step.id,
                    )

            if (
                failure is None
                and status
                not in {ResultStatus.BUSINESS_OUTCOME, ResultStatus.ESCALATED}
                and await runtime_outcome(None)
            ):
                for condition in artifact.success_condition:
                    ok, observed = await surface.check_condition(condition, inputs)
                    if not ok:
                        failure = FailureDetail(
                            category=FailureCategory.CHECKPOINT,
                            message="final success condition failed",
                            expected=condition.description,
                            observed=observed,
                        )
                        break

                missing = [
                    spec.name
                    for spec in artifact.contract.outputs
                    if spec.required and spec.name not in outputs
                ]
                if not failure and missing:
                    failure = FailureDetail(
                        category=FailureCategory.CONTRACT,
                        message=f"required outputs missing: {missing}",
                    )
                if not failure:
                    status = ResultStatus.SUCCESS
                    final_shot = self.evidence_dir / f"{run_id}-success.png"
                    await surface.screenshot(final_shot)
                    screenshots.append(str(final_shot))

        except ContractError as exc:
            failure = FailureDetail(
                category=FailureCategory.CONTRACT, message=str(exc)
            )
        except PolicyViolation as exc:
            failure = FailureDetail(
                category=FailureCategory.POLICY, message=str(exc)
            )
        except LocatorResolutionError as exc:
            failure = FailureDetail(
                category=FailureCategory.LOCATOR,
                message=str(exc),
                locator_attempts=exc.attempts,
            )
        except Exception as exc:
            failure = FailureDetail(
                category=FailureCategory.UNKNOWN,
                message=f"{type(exc).__name__}: {exc}",
            )
        finally:
            if failure and surface.page:
                failure_shot = self.evidence_dir / f"{run_id}-failure.png"
                try:
                    await surface.screenshot(failure_shot)
                    screenshots.append(str(failure_shot))
                    failure.screenshot_path = str(failure_shot)
                except Exception:
                    pass
            try:
                await surface.stop_trace(trace_path)
            except Exception:
                pass
            if failure:
                failure.trace_path = str(trace_path)
            if handoff:
                await handoff.close()
            await surface.close()

        finished = datetime.now(timezone.utc)
        if status == ResultStatus.FAILURE and failure is None:
            failure = FailureDetail(
                category=FailureCategory.UNKNOWN,
                message="run stopped without a terminal result",
            )
        result = RunResult(
            run_id=run_id,
            capability_id=artifact.capability.id,
            status=status,
            outcome_code=outcome_code,
            outputs=outputs,
            failure=failure,
            evidence=EvidenceRefs(
                log_path=str(log_path),
                screenshots=screenshots,
                trace_path=str(trace_path),
                result_path=str(result_path),
            ),
            metrics=RunMetrics(
                started_at=started,
                finished_at=finished,
                duration_ms=int((finished - started).total_seconds() * 1000),
                steps_attempted=attempted,
                retries=retries,
                model_calls=0,
            ),
        )
        persisted = result.model_copy(deep=True)
        persisted.outputs = redact_outputs_for_persistence(
            artifact.contract, artifact.safety, persisted.outputs
        )
        save_result(persisted, result_path)
        if logger:
            logger.emit(
                "run_finished",
                "system",
                status=result.status.value,
                outcome_code=result.outcome_code,
                result_path=str(result_path),
            )
        return result
