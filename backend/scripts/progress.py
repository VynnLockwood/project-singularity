"""Real progress of a background script job: the stage, how far through it, and a short activity list.

Only table names and counts go in `item` and `log`: never row values or statement text."""
from __future__ import annotations

import time
from typing import Callable

from django.utils import timezone

KEEP = 20


class Progress:
    def __init__(self, write: Callable[[dict], None], clock=time.monotonic, interval: float = 0.5):
        self._write, self._clock, self._interval = write, clock, interval
        self._state = {"phase": "queued", "done": 0, "total": None, "item": None, "stage_started": None}
        self._activity: list[dict] = []
        self._last = 0.0

    def stage(self, name: str, total: int | None = None) -> None:
        self._state = {"phase": name, "done": 0, "total": total, "item": None,
                       "stage_started": timezone.now().isoformat()}
        self._flush()

    def advance(self, done: int, item: str | None = None) -> None:
        total = self._state["total"]
        if total is not None:
            done = min(done, total)
        self._state.update(done=done, item=item)
        if done == total or self._clock() - self._last >= self._interval:
            self._flush()

    def log(self, text: str) -> None:
        self._activity = [*self._activity, {"at": timezone.now().isoformat(), "text": text}][-KEEP:]
        self._flush()

    def _flush(self) -> None:
        self._last = self._clock()
        self._write({**self._state, "activity": list(self._activity)})
