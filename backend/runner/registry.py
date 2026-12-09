"""Long actions: each kind has a `check` (runs in the request, raises to refuse) and a `run` (runs in the child)."""
from typing import Callable, NamedTuple


class Spec(NamedTuple):
    check: Callable   # (user, target, args) -> None; raises to refuse
    run: Callable     # (job, track) -> dict | None


_REGISTRY: dict[str, Spec] = {}


def register(kind: str, check: Callable, run: Callable) -> None:
    _REGISTRY[kind] = Spec(check, run)


def unregister(kind: str) -> None:
    _REGISTRY.pop(kind, None)


def get(kind: str) -> Spec:
    try:
        return _REGISTRY[kind]
    except KeyError:
        raise KeyError(f"unknown job kind {kind!r}") from None
