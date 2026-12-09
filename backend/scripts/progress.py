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
        self.stage_id = 0

    @property
    def phase(self) -> str:
        return self._state["phase"]

    @property
    def activity(self) -> list[dict]:
        return list(self._activity)

    def stage(self, name: str, total: int | None = None) -> None:
        self._state = {"phase": name, "done": 0, "total": total, "item": None,
                       "stage_started": timezone.now().isoformat()}
        self.stage_id += 1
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


STEP = 1000   # rows between two reports


def as_progress(progress) -> "Progress":
    """A Progress as it is; a plain `callable(phase)` (older callers) is told each new stage; None is silent."""
    if isinstance(progress, Progress):
        return progress
    seen: list[str] = []

    def write(data: dict) -> None:
        if progress is not None and data["phase"] not in ("linking", *seen):
            seen.append(data["phase"])
            progress(data["phase"])
    return Progress(write)


def count_rows(parsed, track: Progress, verb: str | None = None, log_phase: str = "checking") -> None:
    """Wrap every row stream of `parsed` so reading its rows moves `track` (and, with `verb`, logs each table while the stage is `log_phase`).

    Counts add up across tables within one stage; a new stage starts again at zero."""
    seen = {"stage": None, "done": 0}

    def wrap(stream, rows):
        def counted():
            if seen["stage"] != track.stage_id:
                seen.update(stage=track.stage_id, done=0)
            base, n = seen["done"], 0
            for n, row in enumerate(rows(), 1):
                if n % STEP == 0:
                    track.advance(base + n, stream.table)
                yield row
            seen["done"] = base + n
            track.advance(seen["done"], stream.table)
            if verb and track.phase == log_phase:
                track.log(f"{verb} {stream.table}: {n:,} {'row' if n == 1 else 'rows'}")
        return counted

    for stream in parsed.streams.values():
        stream.rows = wrap(stream, stream.rows)
