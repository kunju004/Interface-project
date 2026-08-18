from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from .models import CapabilityContract, InputSpec, ValueType

_TOKEN = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class ContractError(ValueError):
    pass


def coerce_value(spec: InputSpec, raw: Any) -> Any:
    try:
        if spec.type == ValueType.STRING:
            value = str(raw)
        elif spec.type == ValueType.INTEGER:
            value = int(raw)
        elif spec.type == ValueType.NUMBER:
            value = float(raw)
        elif spec.type == ValueType.BOOLEAN:
            if isinstance(raw, bool):
                value = raw
            elif str(raw).lower() in {"1", "true", "yes", "y"}:
                value = True
            elif str(raw).lower() in {"0", "false", "no", "n"}:
                value = False
            else:
                raise ValueError("expected boolean")
        elif spec.type == ValueType.MONEY:
            value = Decimal(str(raw).replace("$", "").replace(",", "")).quantize(Decimal("0.01"))
        else:
            raise ValueError(f"unsupported type: {spec.type}")
    except (ValueError, TypeError, InvalidOperation) as exc:
        raise ContractError(f"invalid value for {spec.name}: {exc}") from exc

    validation = spec.validation
    string_value = str(value)
    if validation.pattern and not re.fullmatch(validation.pattern, string_value):
        raise ContractError(f"input {spec.name!r} does not match {validation.pattern!r}")
    if validation.enum is not None and string_value not in validation.enum:
        raise ContractError(f"input {spec.name!r} must be one of {validation.enum!r}")
    if validation.minimum is not None and float(value) < validation.minimum:
        raise ContractError(f"input {spec.name!r} must be >= {validation.minimum}")
    if validation.maximum is not None and float(value) > validation.maximum:
        raise ContractError(f"input {spec.name!r} must be <= {validation.maximum}")
    return value


def validate_inputs(contract: CapabilityContract, supplied: dict[str, Any]) -> dict[str, Any]:
    specs = {item.name: item for item in contract.inputs}
    unknown = set(supplied) - set(specs)
    if unknown:
        raise ContractError(f"unknown inputs: {sorted(unknown)}")
    result: dict[str, Any] = {}
    for name, spec in specs.items():
        if name not in supplied:
            if spec.required:
                raise ContractError(f"missing required input: {name}")
            continue
        result[name] = coerce_value(spec, supplied[name])
    return result


def stringify(value: Any) -> str:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def render_template(template: str, values: dict[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise ContractError(f"template references missing input: {name}")
        return stringify(values[name])

    return _TOKEN.sub(replace, template)


def parameter_token(name: str) -> str:
    return "{{" + name + "}}"
