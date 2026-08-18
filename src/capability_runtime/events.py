from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .models import EventRecord
from .redaction import Redactor


class EventLogger:
    def __init__(self, path: Path, run_id: str, redactor: Redactor | None = None) -> None:
        self.path = path
        self.run_id = run_id
        self.redactor = redactor or Redactor()
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def emit(self, event: str, actor: str, **data: Any) -> None:
        record = EventRecord(run_id=self.run_id, event=event, actor=actor, data=self.redactor.redact(data))
        line = json.dumps(record.model_dump(mode="json"), sort_keys=True)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
