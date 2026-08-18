from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from .models import ActionKind, ControlTarget, RiskClass, SafetySpec


class PolicyViolation(RuntimeError):
    pass


class HumanApprovalRequired(RuntimeError):
    pass


_RISK_ORDER = {RiskClass.READ_ONLY: 0, RiskClass.REVERSIBLE: 1, RiskClass.IRREVERSIBLE: 2}
_IRREVERSIBLE = re.compile(
    r"(?i)\b(confirm(?:\s+and)?\s+(?:create|submit|send|post)|delete|close account|"
    r"submit transfer|send payment|post transaction|finalize)\b"
)
_REVERSIBLE = re.compile(r"(?i)\b(open|add|edit|update|review|continue|next|prepare|start)\b")


def classify_risk(action: ActionKind, target: ControlTarget | None) -> RiskClass:
    if action in {ActionKind.EXTRACT, ActionKind.WAIT, ActionKind.PRESS, ActionKind.NAVIGATE}:
        return RiskClass.READ_ONLY
    if action in {ActionKind.FILL, ActionKind.SELECT}:
        return RiskClass.REVERSIBLE
    name = target.semantic_name if target else ""
    if _IRREVERSIBLE.search(name):
        return RiskClass.IRREVERSIBLE
    if _REVERSIBLE.search(name):
        return RiskClass.REVERSIBLE
    return RiskClass.READ_ONLY


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    requires_human: bool
    reason: str


class PolicyEngine:
    def __init__(self, spec: SafetySpec) -> None:
        self.spec = spec
        self._origins = {origin.rstrip("/") for origin in spec.allowed_origins}
        self._paths = [re.compile(pattern) for pattern in spec.allowed_path_patterns]
        self._blocked = [re.compile(pattern, re.IGNORECASE) for pattern in spec.blocked_control_name_patterns]

    def check_url(self, url: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme in {"about", "data"}:
            return
        origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if origin not in self._origins:
            raise PolicyViolation(f"origin not allowlisted: {origin}")
        if not any(pattern.fullmatch(parsed.path) for pattern in self._paths):
            raise PolicyViolation(f"path not allowlisted: {parsed.path}")

    def evaluate_action(
        self,
        action: ActionKind,
        target: ControlTarget | None,
        current_url: str,
        risk: RiskClass | None = None,
        human_approved: bool = False,
    ) -> PolicyDecision:
        self.check_url(current_url)
        if action not in self.spec.allowed_actions:
            return PolicyDecision(False, False, f"action type not allowed: {action.value}")
        name = target.semantic_name if target else ""
        for pattern in self._blocked:
            if pattern.search(name):
                return PolicyDecision(False, False, f"control blocked by policy: {name!r}")
        effective = risk or classify_risk(action, target)
        if effective in self.spec.require_human_for and not human_approved:
            return PolicyDecision(False, True, f"{effective.value} action requires human approval")
        if _RISK_ORDER[effective] > _RISK_ORDER[self.spec.max_unattended_risk]:
            return PolicyDecision(False, True, f"risk {effective.value} exceeds unattended threshold")
        return PolicyDecision(True, False, "allowed")

    def enforce_action(self, *args, **kwargs) -> None:
        decision = self.evaluate_action(*args, **kwargs)
        if decision.allowed:
            return
        if decision.requires_human:
            raise HumanApprovalRequired(decision.reason)
        raise PolicyViolation(decision.reason)
