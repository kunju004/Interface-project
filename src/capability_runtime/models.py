from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class ValueType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    MONEY = "money"


class Sensitivity(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    PII = "pii"
    FINANCIAL = "financial"
    SECRET = "secret"


class RiskClass(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE = "reversible"
    IRREVERSIBLE = "irreversible"


class ActionKind(StrEnum):
    NAVIGATE = "navigate"
    CLICK = "click"
    FILL = "fill"
    SELECT = "select"
    PRESS = "press"
    WAIT = "wait"
    EXTRACT = "extract"


class DecisionKind(StrEnum):
    CLICK = "click"
    FILL = "fill"
    SELECT = "select"
    PRESS = "press"
    WAIT = "wait"
    EXTRACT = "extract"
    FINISH = "finish"
    ESCALATE = "escalate"


class LocatorStrategy(StrEnum):
    ROLE = "role"
    LABEL = "label"
    PLACEHOLDER = "placeholder"
    TEXT = "text"
    TITLE = "title"
    ALT = "alt"
    CSS = "css"
    XPATH = "xpath"
    COORDINATES = "coordinates"


class ConditionKind(StrEnum):
    VISIBLE = "visible"
    HIDDEN = "hidden"
    TEXT_MATCHES = "text_matches"
    VALUE_EQUALS = "value_equals"
    VALUE_NOT_EMPTY = "value_not_empty"
    URL_MATCHES = "url_matches"
    PAGE_CONTAINS = "page_contains"
    NETWORK_IDLE = "network_idle"


class OutcomeClass(StrEnum):
    BUSINESS = "business_outcome"
    RECOVERABLE = "recoverable"
    HUMAN_REQUIRED = "human_required"
    HARD_FAILURE = "hard_failure"


class ResultStatus(StrEnum):
    SUCCESS = "success"
    BUSINESS_OUTCOME = "business_outcome"
    FAILURE = "failure"
    ESCALATED = "escalated"


class FailureCategory(StrEnum):
    POLICY = "policy_violation"
    LOCATOR = "locator_resolution"
    CHECKPOINT = "checkpoint_failed"
    SURFACE = "surface_error"
    TIMEOUT = "timeout"
    PROVIDER = "provider_error"
    CONTRACT = "contract_error"
    HUMAN_TIMEOUT = "human_timeout"
    BUSINESS = "business_outcome"
    UNKNOWN = "unknown"


class ControlOwner(StrEnum):
    AUTOMATION = "automation"
    HUMAN = "human"
    NONE = "none"


class ApprovalState(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    RETIRED = "retired"


class InputValidation(StrictModel):
    pattern: str | None = None
    minimum: float | None = None
    maximum: float | None = None
    enum: list[str] | None = None


class InputSpec(StrictModel):
    name: str
    type: ValueType
    description: str
    required: bool = True
    sensitivity: Sensitivity = Sensitivity.INTERNAL
    validation: InputValidation = Field(default_factory=InputValidation)


class OutputSpec(StrictModel):
    name: str
    type: ValueType
    description: str
    sensitivity: Sensitivity = Sensitivity.INTERNAL
    required: bool = True


class FrameSelector(StrictModel):
    name: str | None = None
    url_pattern: str | None = None
    index: int | None = None

    @model_validator(mode="after")
    def has_selector(self) -> "FrameSelector":
        if self.name is None and self.url_pattern is None and self.index is None:
            raise ValueError("frame selector requires name, url_pattern, or index")
        return self


class LocatorCandidate(StrictModel):
    strategy: LocatorStrategy
    value: str
    role: str | None = None
    exact: bool = True
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    rationale: str = ""

    @model_validator(mode="after")
    def validate_role(self) -> "LocatorCandidate":
        if self.strategy == LocatorStrategy.ROLE and not self.role:
            raise ValueError("role locators require role")
        return self


class ControlFingerprint(StrictModel):
    tag: str | None = None
    input_type: str | None = None
    nearby_text: str | None = None
    stable_attributes: dict[str, str] = Field(default_factory=dict)


class ControlTarget(StrictModel):
    semantic_name: str
    frame_path: list[FrameSelector] = Field(default_factory=list)
    candidates: list[LocatorCandidate] = Field(min_length=1)
    fingerprint: ControlFingerprint = Field(default_factory=ControlFingerprint)


class RetryPolicy(StrictModel):
    max_attempts: int = Field(default=2, ge=1, le=5)
    backoff_ms: int = Field(default=400, ge=0, le=30_000)
    retry_on: list[str] = Field(default_factory=lambda: ["timeout", "detached", "transient_load"])


class Condition(StrictModel):
    kind: ConditionKind
    target: ControlTarget | None = None
    expected: str | None = None
    timeout_ms: int = Field(default=3_000, ge=50, le=120_000)
    description: str = ""

    @model_validator(mode="after")
    def validate_shape(self) -> "Condition":
        target_required = {
            ConditionKind.VISIBLE,
            ConditionKind.HIDDEN,
            ConditionKind.TEXT_MATCHES,
            ConditionKind.VALUE_EQUALS,
        }
        expected_required = {
            ConditionKind.TEXT_MATCHES,
            ConditionKind.VALUE_EQUALS,
            ConditionKind.URL_MATCHES,
            ConditionKind.PAGE_CONTAINS,
        }
        if self.kind in target_required and self.target is None:
            raise ValueError(f"{self.kind} requires target")
        if self.kind in expected_required and self.expected is None:
            raise ValueError(f"{self.kind} requires expected")
        return self


class ActionStep(StrictModel):
    id: str
    description: str
    action: ActionKind
    target: ControlTarget | None = None
    value_template: str | None = None
    output_name: str | None = None
    risk: RiskClass = RiskClass.READ_ONLY
    timeout_ms: int = Field(default=10_000, ge=100, le=120_000)
    retry: RetryPolicy = Field(default_factory=RetryPolicy)
    preconditions: list[Condition] = Field(default_factory=list)
    checkpoint: list[Condition] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_action_shape(self) -> "ActionStep":
        target_actions = {
            ActionKind.CLICK,
            ActionKind.FILL,
            ActionKind.SELECT,
            ActionKind.PRESS,
            ActionKind.EXTRACT,
        }
        if self.action in target_actions and self.target is None:
            raise ValueError(f"{self.action} requires target")
        if self.action in {ActionKind.FILL, ActionKind.SELECT, ActionKind.PRESS} and self.value_template is None:
            raise ValueError(f"{self.action} requires value_template")
        if self.action == ActionKind.EXTRACT and not self.output_name:
            raise ValueError("extract requires output_name")
        return self


class OutcomeRule(StrictModel):
    code: str
    classification: OutcomeClass
    description: str
    when: list[Condition] = Field(min_length=1)
    result: dict[str, Any] = Field(default_factory=dict)
    retry: RetryPolicy | None = None


class SafetySpec(StrictModel):
    allowed_actions: list[ActionKind]
    allowed_origins: list[str]
    allowed_path_patterns: list[str]
    max_unattended_risk: RiskClass = RiskClass.REVERSIBLE
    blocked_control_name_patterns: list[str] = Field(default_factory=list)
    require_human_for: list[RiskClass] = Field(default_factory=lambda: [RiskClass.IRREVERSIBLE])
    never_persist: list[Sensitivity] = Field(
        default_factory=lambda: [Sensitivity.PII, Sensitivity.FINANCIAL, Sensitivity.SECRET]
    )


class TargetSpec(StrictModel):
    surface: Literal["web"] = "web"
    app_family: str
    entrypoint_template: str
    recorded_variant: str
    version: str = "demo-1"
    variant_input: str | None = "tenant"


class TenantOverride(StrictModel):
    entrypoint_template: str | None = None
    step_targets: dict[str, ControlTarget] = Field(default_factory=dict)


class CompatibilitySpec(StrictModel):
    vendor_product: str
    supported_versions: list[str] = Field(default_factory=list)
    tenant_overrides: dict[str, TenantOverride] = Field(default_factory=dict)
    drift_fingerprint: dict[str, str] = Field(default_factory=dict)


class CapabilityMetadata(StrictModel):
    id: str
    name: str
    description: str
    version: str = "1.0.0"
    approval_state: ApprovalState = ApprovalState.DRAFT
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source_run_id: str
    discovery_provider: str
    discovery_model: str | None = None


class CapabilityContract(StrictModel):
    inputs: list[InputSpec]
    outputs: list[OutputSpec]

    @model_validator(mode="after")
    def unique_names(self) -> "CapabilityContract":
        inputs = [item.name for item in self.inputs]
        outputs = [item.name for item in self.outputs]
        if len(inputs) != len(set(inputs)):
            raise ValueError("input names must be unique")
        if len(outputs) != len(set(outputs)):
            raise ValueError("output names must be unique")
        return self


class CapabilityArtifact(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    capability: CapabilityMetadata
    target: TargetSpec
    contract: CapabilityContract
    steps: list[ActionStep]
    success_condition: list[Condition] = Field(min_length=1)
    outcomes: list[OutcomeRule] = Field(default_factory=list)
    safety: SafetySpec
    compatibility: CompatibilitySpec
    artifact_digest: str | None = None

    @model_validator(mode="after")
    def validate_references(self) -> "CapabilityArtifact":
        step_ids = [step.id for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("step ids must be unique")
        outputs = {item.name for item in self.contract.outputs}
        extracted = {step.output_name for step in self.steps if step.action == ActionKind.EXTRACT}
        unknown = {name for name in extracted if name and name not in outputs}
        if unknown:
            raise ValueError(f"extract steps reference undeclared outputs: {sorted(unknown)}")
        return self

    def canonical_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"artifact_digest"})

    def compute_digest(self) -> str:
        data = json.dumps(self.canonical_payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(data.encode()).hexdigest()

    def seal(self) -> "CapabilityArtifact":
        self.artifact_digest = self.compute_digest()
        return self

    def verify_digest(self) -> bool:
        return bool(self.artifact_digest) and self.artifact_digest == self.compute_digest()


class GoalRequest(StrictModel):
    capability_id: str
    capability_name: str
    capability_description: str
    goal: str
    target: TargetSpec
    contract: CapabilityContract
    outcomes: list[OutcomeRule] = Field(default_factory=list)
    safety: SafetySpec
    compatibility: CompatibilitySpec
    max_steps: int = Field(default=20, ge=1, le=100)
    timeout_seconds: int = Field(default=180, ge=1, le=3_600)


class ObservedControl(StrictModel):
    ref: str
    semantic_name: str
    role: str
    tag: str
    input_type: str | None = None
    value: str | None = None
    options: list[str] = Field(default_factory=list)
    frame_path: list[FrameSelector] = Field(default_factory=list)
    target: ControlTarget
    bounding_box: dict[str, float] | None = None


class Observation(StrictModel):
    sequence: int
    url: str
    title: str
    visible_text: str
    aria_snapshot: str
    controls: list[ObservedControl]
    screenshot_png: bytes = Field(repr=False)
    state_fingerprint: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)


class ActionDecision(StrictModel):
    kind: DecisionKind
    reason: str
    element_ref: str | None = None
    input_name: str | None = None
    literal_value: str | None = None
    output_name: str | None = None
    success_ref: str | None = None
    success_text: str | None = None
    escalation_reason: str | None = None
    wait_ms: int | None = Field(default=None, ge=100, le=30_000)

    @model_validator(mode="after")
    def validate_decision(self) -> "ActionDecision":
        element_actions = {
            DecisionKind.CLICK,
            DecisionKind.FILL,
            DecisionKind.SELECT,
            DecisionKind.PRESS,
            DecisionKind.EXTRACT,
        }
        if self.kind in element_actions and not self.element_ref:
            raise ValueError(f"{self.kind} requires element_ref")
        if self.kind in {DecisionKind.FILL, DecisionKind.SELECT, DecisionKind.PRESS}:
            if bool(self.input_name) == bool(self.literal_value):
                raise ValueError(f"{self.kind} requires exactly one of input_name or literal_value")
        if self.kind == DecisionKind.EXTRACT and not self.output_name:
            raise ValueError("extract requires output_name")
        if self.kind == DecisionKind.FINISH and not (self.success_ref or self.success_text):
            raise ValueError("finish requires success_ref or success_text")
        if self.kind == DecisionKind.ESCALATE and not self.escalation_reason:
            raise ValueError("escalate requires escalation_reason")
        if self.kind == DecisionKind.WAIT and self.wait_ms is None:
            raise ValueError("wait requires wait_ms")
        return self


class RecordedStep(StrictModel):
    decision: ActionDecision
    action: ActionStep | None = None
    observation_before_fingerprint: str
    observation_after_fingerprint: str | None = None
    extracted_value: Any | None = None


class LocatorAttempt(StrictModel):
    strategy: LocatorStrategy
    value: str
    matched_count: int | None = None
    error: str | None = None


class FailureDetail(StrictModel):
    category: FailureCategory
    message: str
    step_id: str | None = None
    expected: str | None = None
    observed: str | None = None
    locator_attempts: list[LocatorAttempt] = Field(default_factory=list)
    screenshot_path: str | None = None
    trace_path: str | None = None


class EvidenceRefs(StrictModel):
    log_path: str
    screenshots: list[str] = Field(default_factory=list)
    trace_path: str | None = None
    artifact_path: str | None = None
    result_path: str | None = None


class RunMetrics(StrictModel):
    started_at: datetime
    finished_at: datetime
    duration_ms: int
    steps_attempted: int
    retries: int = 0
    model_calls: int = 0


class RunResult(StrictModel):
    run_id: str
    capability_id: str
    status: ResultStatus
    outcome_code: str | None = None
    outputs: dict[str, Any] = Field(default_factory=dict)
    failure: FailureDetail | None = None
    evidence: EvidenceRefs
    metrics: RunMetrics


class InterventionRequest(StrictModel):
    id: str
    run_id: str
    capability_id: str
    goal: str
    step_id: str | None = None
    reason: str
    current_url: str
    screenshot_path: str
    owner_before: ControlOwner
    owner_after: ControlOwner
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class EventRecord(StrictModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    run_id: str
    event: str
    actor: str
    data: dict[str, Any] = Field(default_factory=dict)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
