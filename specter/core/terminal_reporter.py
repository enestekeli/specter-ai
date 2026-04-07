from __future__ import annotations

import sys
import threading
import time
from datetime import datetime
from typing import Any, TextIO


class TerminalReporter:
    def __init__(
        self,
        name: str,
        *,
        enabled: bool = True,
        stream: TextIO | None = None,
        throttle_seconds: float = 0.75,
    ) -> None:
        self.name = name
        self.enabled = enabled
        self.stream = stream or sys.stdout
        self.throttle_seconds = throttle_seconds
        self._lock = threading.Lock()
        self._last_progress_at: dict[str, float] = {}

    def info(self, message: str, /, **fields: Any) -> None:
        self._emit("INFO", message, **fields)

    def warn(self, message: str, /, **fields: Any) -> None:
        self._emit("WARN", message, **fields)

    def error(self, message: str, /, **fields: Any) -> None:
        self._emit("ERROR", message, **fields)

    def progress(
        self,
        stage: str,
        *,
        current: int,
        total: int | None = None,
        force: bool = False,
        **fields: Any,
    ) -> None:
        now = time.monotonic()
        last = self._last_progress_at.get(stage, 0.0)
        if not force and (now - last) < self.throttle_seconds:
            return
        self._last_progress_at[stage] = now
        payload = dict(fields)
        payload["current"] = current
        if total is not None:
            payload["total"] = total
            if total > 0:
                payload["percent"] = f"{(current / total) * 100:.1f}%"
        self._emit("PROGRESS", stage, **payload)

    def summary(self, message: str, /, **fields: Any) -> None:
        self._emit("DONE", message, **fields)

    def _emit(self, level: str, message: str, **fields: Any) -> None:
        if not self.enabled:
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        rendered_fields = " | ".join(f"{key}={self._stringify(value)}" for key, value in fields.items() if value is not None)
        line = f"[{stamp}] [{self.name}] {level} {message}"
        if rendered_fields:
            line = f"{line} | {rendered_fields}"
        with self._lock:
            self.stream.write(line + "\n")
            self.stream.flush()

    @staticmethod
    def _stringify(value: Any) -> str:
        if isinstance(value, float):
            return f"{value:.3f}"
        return str(value)
