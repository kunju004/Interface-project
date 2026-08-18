from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from .events import EventLogger
from .models import ControlOwner


class ControlLeaseError(RuntimeError):
    pass


@dataclass
class ControlLease:
    run_id: str
    logger: EventLogger
    owner: ControlOwner = ControlOwner.AUTOMATION
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    async def assert_owner(self, expected: ControlOwner) -> None:
        async with self._lock:
            if self.owner != expected:
                raise ControlLeaseError(f"control owner is {self.owner.value}, expected {expected.value}")

    async def transfer(self, expected: ControlOwner, new: ControlOwner, actor: str, reason: str) -> None:
        async with self._lock:
            if self.owner != expected:
                raise ControlLeaseError(
                    f"cannot transfer from {expected.value}; current owner is {self.owner.value}"
                )
            old = self.owner
            self.owner = new
            self.logger.emit(
                "control_transferred",
                actor,
                owner_before=old.value,
                owner_after=new.value,
                reason=reason,
            )
