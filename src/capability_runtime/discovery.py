from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from .artifact_io import save_artifact, save_result
from .compiler import build_action_step, compile_artifact
from .control import ControlLease
from .events import EventLogger
from .handoff import HandoffCoordinator, complete_manual_review
from .models import (
    ActionKind,
    DecisionKind,
    EvidenceRefs,
    FailureCategory,
    FailureDetail,
    ControlOwner,
    GoalRequest,
    OutcomeClass,
    RecordedStep,
    ResultStatus,
    RunMetrics,
    RunResult,
)
from .outcomes import match_outcome
from .policy import HumanApprovalRequired, PolicyEngine, PolicyViolation, classify_risk
from .providers.base import DecisionProvider
from .redaction import Redactor, redact_outputs_for_persistence
from .surface.base import LocatorResolutionError
from .surface.playwright_surface import PlaywrightSurface
from .templating import ContractError, render_template, validate_inputs

_DECISION_ACTION = {
    DecisionKind.CLICK: ActionKind.CLICK,
    DecisionKind.FILL: ActionKind.FILL,
    DecisionKind.SELECT: ActionKind.SELECT,
    DecisionKind.PRESS: ActionKind.PRESS,
    DecisionKind.WAIT: ActionKind.WAIT,
    DecisionKind.EXTRACT: ActionKind.EXTRACT,
}


class DiscoveryRunner:
    def __init__(
        self,
        *,
        request: GoalRequest,
        provider: DecisionProvider,
        inputs: dict[str, Any],
        artifact_path: Path,
        evidence_dir: Path,
        headless: bool = True,
        handoff_mode: Literal["manual", "auto", "disabled"] = "disabled",
        console_port: int = 7331,
    ) -> None:
        self.request = request
        self.provider = provider
        self.raw_inputs = inputs
        self.artifact_path = artifact_path
        self.evidence_dir = evidence_dir
        self.headless = headless
        self.handoff_mode = handoff_mode
        self.console_port = console_port

    async def run(self) -> RunResult:
        run_id = f"discover-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        started = datetime.now(timezone.utc)
        started_clock = time.monotonic()
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.evidence_dir / f"{run_id}.jsonl"
        trace_path = self.evidence_dir / f"{run_id}-trace.zip"
        result_path = self.evidence_dir / f"{run_id}-result.yaml"
        screenshots: list[str] = []
        outputs: dict[str, Any] = {}
        recorded: list[RecordedStep] = []
        retries = 0
        recovery_attempts: dict[str, int] = {}
        model_calls = 0
        status = ResultStatus.FAILURE
        outcome_code: str | None = None
        failure: FailureDetail | None = None
        artifact_written: str | None = None
        inputs: dict[str, Any] = {}
        surface = PlaywrightSurface(headless=self.headless)
        handoff: HandoffCoordinator | None = None
        logger: EventLogger | None = None

        try:
            inputs = validate_inputs(self.request.contract, self.raw_inputs)
            redactor = Redactor(self.request.contract, inputs)
            logger = EventLogger(log_path, run_id, redactor)
            policy = PolicyEngine(self.request.safety)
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
            entrypoint = render_template(self.request.target.entrypoint_template, inputs)
            logger.emit(
                "run_started", "system", mode="discovery", provider=self.provider.name,
                model=self.provider.model, capability_id=self.request.capability_id,
                entrypoint=entrypoint,
            )
            await surface.start(entrypoint)
            await surface.start_trace()
            for url in surface.all_urls:
                policy.check_url(url)
            start_shot = self.evidence_dir / f"{run_id}-start.png"
            await surface.screenshot(start_shot)
            screenshots.append(str(start_shot))

            sequence = 0
            terminal = False
            while not terminal and len(recorded) < self.request.max_steps:
                if time.monotonic() - started_clock > self.request.timeout_seconds:
                    failure = FailureDetail(
                        category=FailureCategory.TIMEOUT,
                        message=f"discovery exceeded {self.request.timeout_seconds}s",
                    )
                    break
                observation = await surface.observe(sequence)
                sequence += 1

                rule, observed = await match_outcome(surface, self.request.outcomes, inputs)
                if rule:
                    logger.emit(
                        "outcome_detected", "automation", code=rule.code,
                        classification=rule.classification.value, observed=observed,
                    )
                    if rule.classification == OutcomeClass.BUSINESS:
                        status = ResultStatus.BUSINESS_OUTCOME
                        outcome_code = rule.code
                        outputs.update(rule.result)
                        terminal = True
                        continue
                    if rule.classification == OutcomeClass.HARD_FAILURE:
                        failure = FailureDetail(
                            category=FailureCategory.SURFACE,
                            message=rule.description,
                            observed=" | ".join(observed),
                        )
                        terminal = True
                        continue
                    if rule.classification == OutcomeClass.RECOVERABLE:
                        retry = rule.retry
                        recovery_attempts[rule.code] = recovery_attempts.get(rule.code, 0) + 1
                        max_attempts = retry.max_attempts if retry else 2
                        if recovery_attempts[rule.code] > max_attempts:
                            failure = FailureDetail(
                                category=FailureCategory.TIMEOUT,
                                message=(
                                    "recoverable condition exhausted its retry budget: "
                                    f"{rule.code}"
                                ),
                                observed=" | ".join(observed),
                            )
                            terminal = True
                            continue
                        logger.emit(
                            "recovery_wait",
                            "automation",
                            code=rule.code,
                            attempt=recovery_attempts[rule.code],
                            max_attempts=max_attempts,
                        )
                        await asyncio.sleep((retry.backoff_ms if retry else 500) / 1000)
                        retries += 1
                        continue
                    if rule.classification == OutcomeClass.HUMAN_REQUIRED:
                        resolved, _ = await handoff.intervene(
                            run_id=run_id, capability_id=self.request.capability_id,
                            goal=self.request.goal, reason=rule.description, step_id=None,
                        )
                        if resolved:
                            continue
                        status = ResultStatus.ESCALATED
                        outcome_code = rule.code
                        terminal = True
                        continue

                await lease.assert_owner(ControlOwner.AUTOMATION)
                decision = await self.provider.decide(
                    self.request, inputs, observation, recorded, outputs
                )
                if self.provider.model:
                    model_calls += 1
                logger.emit(
                    "agent_decision", "model" if self.provider.model else "test-double",
                    kind=decision.kind.value, reason=decision.reason,
                    element_ref=decision.element_ref, input_name=decision.input_name,
                    output_name=decision.output_name,
                )

                if decision.kind == DecisionKind.FINISH:
                    missing = [
                        spec.name for spec in self.request.contract.outputs
                        if spec.required and spec.name not in outputs
                    ]
                    if missing:
                        failure = FailureDetail(
                            category=FailureCategory.CONTRACT,
                            message=f"provider finished before required outputs: {missing}",
                        )
                        terminal = True
                        continue
                    artifact = compile_artifact(
                        request=self.request, source_run_id=run_id,
                        provider_name=self.provider.name, provider_model=self.provider.model,
                        recorded=recorded, finish_decision=decision,
                        finish_observation=observation,
                    )
                    save_artifact(artifact, self.artifact_path)
                    artifact_written = str(self.artifact_path)
                    status = ResultStatus.SUCCESS
                    final_shot = self.evidence_dir / f"{run_id}-success.png"
                    await surface.screenshot(final_shot)
                    screenshots.append(str(final_shot))
                    logger.emit(
                        "artifact_emitted", "automation", artifact_path=artifact_written,
                        artifact_digest=artifact.artifact_digest,
                    )
                    terminal = True
                    continue

                if decision.kind == DecisionKind.ESCALATE:
                    resolved, _ = await handoff.intervene(
                        run_id=run_id, capability_id=self.request.capability_id,
                        goal=self.request.goal,
                        reason=decision.escalation_reason or decision.reason,
                        step_id=None,
                    )
                    if resolved:
                        continue
                    status = ResultStatus.ESCALATED
                    outcome_code = "provider_escalation"
                    terminal = True
                    continue

                action = _DECISION_ACTION[decision.kind]
                control = next(
                    (item for item in observation.controls if item.ref == decision.element_ref), None
                )
                target = control.target if control else None
                risk = classify_risk(action, target)
                for url in surface.all_urls:
                    policy.check_url(url)
                try:
                    policy.enforce_action(action, target, surface.current_url, risk=risk)
                except HumanApprovalRequired as exc:
                    resolved, _ = await handoff.intervene(
                        run_id=run_id, capability_id=self.request.capability_id,
                        goal=self.request.goal, reason=str(exc), step_id=None,
                    )
                    if resolved:
                        continue
                    status = ResultStatus.ESCALATED
                    outcome_code = "policy_approval_required"
                    terminal = True
                    continue

                extracted = await surface.execute_decision(decision, observation, inputs)
                if decision.kind == DecisionKind.EXTRACT:
                    outputs[decision.output_name or "output"] = extracted
                    logger.emit(
                        "output_extracted", "automation",
                        output_name=decision.output_name, value=extracted,
                    )
                after = await surface.observe(sequence)
                sequence += 1
                step = build_action_step(len(recorded) + 1, decision, observation, after)
                recorded.append(
                    RecordedStep(
                        decision=decision, action=step,
                        observation_before_fingerprint=observation.state_fingerprint,
                        observation_after_fingerprint=after.state_fingerprint,
                        extracted_value=extracted,
                    )
                )
                logger.emit(
                    "action_recorded", "automation", step_id=step.id,
                    action=step.action.value, risk=step.risk.value,
                    target=step.target.semantic_name if step.target else None,
                    locator_candidates=(
                        [item.model_dump(mode="json") for item in step.target.candidates]
                        if step.target else []
                    ),
                )

            if not terminal and failure is None:
                failure = FailureDetail(
                    category=FailureCategory.TIMEOUT,
                    message=f"discovery hit max_steps={self.request.max_steps}",
                )

        except ContractError as exc:
            failure = FailureDetail(category=FailureCategory.CONTRACT, message=str(exc))
        except PolicyViolation as exc:
            failure = FailureDetail(category=FailureCategory.POLICY, message=str(exc))
        except LocatorResolutionError as exc:
            failure = FailureDetail(
                category=FailureCategory.LOCATOR, message=str(exc), locator_attempts=exc.attempts
            )
        except Exception as exc:
            failure = FailureDetail(category=FailureCategory.UNKNOWN, message=f"{type(exc).__name__}: {exc}")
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
            failure = FailureDetail(category=FailureCategory.UNKNOWN, message="run stopped without terminal result")
        result = RunResult(
            run_id=run_id,
            capability_id=self.request.capability_id,
            status=status,
            outcome_code=outcome_code,
            outputs=outputs,
            failure=failure,
            evidence=EvidenceRefs(
                log_path=str(log_path), screenshots=screenshots,
                trace_path=str(trace_path), artifact_path=artifact_written,
                result_path=str(result_path),
            ),
            metrics=RunMetrics(
                started_at=started, finished_at=finished,
                duration_ms=int((finished - started).total_seconds() * 1000),
                steps_attempted=len(recorded), retries=retries, model_calls=model_calls,
            ),
        )
        persisted = result.model_copy(deep=True)
        persisted.outputs = redact_outputs_for_persistence(
            self.request.contract, self.request.safety, persisted.outputs
        )
        save_result(persisted, result_path)
        if logger:
            logger.emit(
                "run_finished", "system", status=result.status.value,
                outcome_code=result.outcome_code, result_path=str(result_path),
            )
        return result
