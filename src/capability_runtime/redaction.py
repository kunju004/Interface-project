from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from .models import CapabilityContract, SafetySpec, Sensitivity


class Redactor:
    """Best-effort persistence redaction; never mutates live-session values."""

    _TOKEN_PATTERNS = [
        re.compile(r"(?i)(authorization:\s*bearer\s+)[A-Za-z0-9._~+/=-]+"),
        re.compile(r"(?i)(api[_-]?key[=:\s]+)[A-Za-z0-9._~+/=-]+"),
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    ]

    def __init__(
        self,
        contract: CapabilityContract | None = None,
        invocation_values: Mapping[str, Any] | None = None,
    ) -> None:
        self._literal_replacements: list[tuple[str, str]] = []
        self._sensitive_output_names: set[str] = set()
        if contract:
            self._sensitive_output_names = {
                item.name
                for item in contract.outputs
                if item.sensitivity
                in {Sensitivity.PII, Sensitivity.FINANCIAL, Sensitivity.SECRET}
            }
        if contract and invocation_values:
            specs = {item.name: item for item in contract.inputs}
            for name, value in invocation_values.items():
                spec = specs.get(name)
                if not spec or spec.sensitivity == Sensitivity.PUBLIC:
                    continue
                literal = str(value)
                if literal:
                    self._literal_replacements.append(
                        (literal, f"[REDACTED:{spec.sensitivity.value}:{name}]")
                    )
        self._literal_replacements.sort(
            key=lambda item: len(item[0]), reverse=True
        )

    def redact_text(self, value: str) -> str:
        redacted = value
        for literal, replacement in self._literal_replacements:
            redacted = redacted.replace(literal, replacement)
        for pattern in self._TOKEN_PATTERNS:
            if pattern.groups:
                redacted = pattern.sub(r"\1[REDACTED]", redacted)
            else:
                redacted = pattern.sub("[REDACTED]", redacted)
        return redacted

    def redact(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, Mapping):
            output_name = value.get("output_name")
            result: dict[str, Any] = {}
            for key, item in value.items():
                key_text = str(key)
                if key_text in self._sensitive_output_names:
                    result[key_text] = "[REDACTED:sensitive-output]"
                elif (
                    key_text == "value"
                    and output_name in self._sensitive_output_names
                ):
                    result[key_text] = "[REDACTED:sensitive-output]"
                else:
                    result[key_text] = self.redact(item)
            return result
        if isinstance(value, Sequence) and not isinstance(
            value, (str, bytes, bytearray)
        ):
            return [self.redact(item) for item in value]
        return value


def redact_outputs_for_persistence(
    contract: CapabilityContract,
    safety: SafetySpec,
    outputs: Mapping[str, Any],
) -> dict[str, Any]:
    """Keep raw outputs in memory for the caller, but sanitize stored evidence."""
    specs = {item.name: item for item in contract.outputs}
    never_persist = set(safety.never_persist)
    persisted: dict[str, Any] = {}
    for name, value in outputs.items():
        spec = specs.get(name)
        if spec and spec.sensitivity in never_persist:
            persisted[name] = f"[REDACTED:{spec.sensitivity.value}]"
        else:
            persisted[name] = value
    return persisted
