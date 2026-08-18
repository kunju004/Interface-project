import asyncio
from pathlib import Path

import pytest

from capability_runtime.control import ControlLease, ControlLeaseError
from capability_runtime.events import EventLogger
from capability_runtime.models import ControlOwner


def test_control_lease_has_single_explicit_owner(tmp_path: Path) -> None:
    async def scenario() -> None:
        lease = ControlLease("run-1", EventLogger(tmp_path / "events.jsonl", "run-1"))
        await lease.assert_owner(ControlOwner.AUTOMATION)
        await lease.transfer(
            ControlOwner.AUTOMATION,
            ControlOwner.HUMAN,
            "automation",
            "manual review",
        )
        await lease.assert_owner(ControlOwner.HUMAN)
        with pytest.raises(ControlLeaseError):
            await lease.assert_owner(ControlOwner.AUTOMATION)
        await lease.transfer(
            ControlOwner.HUMAN,
            ControlOwner.AUTOMATION,
            "operator",
            "resume",
        )

    asyncio.run(scenario())
