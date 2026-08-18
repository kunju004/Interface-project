from decimal import Decimal
from pathlib import Path

import pytest

from capability_runtime.artifact_io import load_goal_request
from capability_runtime.templating import ContractError, render_template, validate_inputs


REQUEST = Path("examples/open_subaccount.request.yaml")


def test_contract_coerces_and_validates_inputs() -> None:
    request = load_goal_request(REQUEST)
    values = validate_inputs(
        request.contract,
        {
            "tenant": "acme",
            "member_id": "12345",
            "account_type": "Savings",
            "nickname": "Rainy Day",
            "opening_deposit": "25",
        },
    )
    assert values["opening_deposit"] == Decimal("25.00")
    assert render_template(request.target.entrypoint_template, values).endswith(
        "/tenant/acme"
    )


def test_contract_rejects_unknown_or_invalid_inputs() -> None:
    request = load_goal_request(REQUEST)
    base = {
        "tenant": "acme",
        "member_id": "12345",
        "account_type": "Savings",
        "nickname": "Rainy Day",
        "opening_deposit": "25.00",
    }
    with pytest.raises(ContractError, match="unknown inputs"):
        validate_inputs(request.contract, {**base, "surprise": "x"})
    with pytest.raises(ContractError, match="does not match"):
        validate_inputs(request.contract, {**base, "member_id": "abc"})
    with pytest.raises(ContractError, match="must be <="):
        validate_inputs(request.contract, {**base, "opening_deposit": "9000"})
