"""What Lyra raises. `str(error)` always holds the whole story a caller needs."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lyra.models import Param


class LyraError(Exception):
    """Base of every error Lyra raises on purpose."""


class ManifestError(LyraError):
    """A manifest is wrong. `problems` holds every mistake found, not only the first."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


class NotFoundError(LyraError):
    """A name that doesn't exist, with the names that do."""

    def __init__(self, what: str, name: str, known: Iterable[str]) -> None:
        self.what, self.name, self.known = what, name, list(known)
        there = ", ".join(self.known) if self.known else "none"
        super().__init__(f"unknown {what} {name!r}. Known: {there}")


class InputError(LyraError):
    """What the caller gave doesn't fit the stage."""


class ContractError(LyraError):
    """The arguments don't fit the target's function."""

    def __init__(self, message: str, params: Sequence[Param] = ()) -> None:
        self.params = list(params)
        accepted = f". It accepts: {', '.join(param.name for param in self.params)}" if self.params else ""
        super().__init__(message + accepted)


class StageFailed(LyraError):
    """The target raised, couldn't be loaded, or its service answered with an error."""

    def __init__(self, phase: str, type: str, message: str, detail: str = "") -> None:
        self.phase, self.type, self.message, self.detail = phase, type, message, detail
        super().__init__(f"{type} during {phase}: {message}" + (f"\n{detail}" if detail else ""))


class ShapeError(LyraError):
    """The target answered, but the result doesn't hold what the stage must return."""

    def __init__(
        self, message: str, field: str | None = None, path: str | None = None, found: Sequence[str] = ()
    ) -> None:
        self.field, self.path, self.found = field, path, list(found)
        super().__init__(message)


class StageTimeout(LyraError):
    """A call ran, or waited for a busy worker, longer than its limit."""

    def __init__(self, waited_s: float, ran_s: float, worker_ended: bool = True) -> None:
        self.waited_s, self.ran_s = waited_s, ran_s
        if ran_s and not worker_ended:
            text = f"no complete answer within {ran_s:.1f} s. The service may still be working on it"
        elif ran_s:
            text = f"stopped after running {ran_s:.1f} s. The worker was ended, so its loaded models are gone and the next call is cold"
        else:
            text = f"the worker was busy with another call for {waited_s:.1f} s; nothing was run"
        super().__init__(text)


class WorkerError(LyraError):
    """The worker process didn't start, died, or was stopped."""

    def __init__(self, message: str, stderr_tail: str = "") -> None:
        self.stderr_tail = stderr_tail
        super().__init__(message + (f"\nThe end of its error output:\n{stderr_tail}" if stderr_tail else ""))


class TrialStopped(WorkerError):
    """The project was stopped while a trial had it, so the trial can't run anything more."""
