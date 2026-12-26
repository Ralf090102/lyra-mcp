"""What the engine needs from anything that can run a stage."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal, Protocol

from lyra.manifest import Manifest, Stage
from lyra.models import Mapping, StageDescription, StageOutput

State = Literal["stopped", "running", "busy"]


class Connector(Protocol):
    """Runs the stages of one project. Raises only the errors in `lyra.errors`."""

    def describe(self, stage: Stage) -> StageDescription:
        """The target function's parameters."""
        ...

    def call(
        self, stage: Stage, input: dict[str, Any], args: dict[str, Any], mapping: Mapping, detect: bool
    ) -> StageOutput:
        """Run the stage. With `detect`, what `mapping` leaves out is found by looking at the result."""
        ...

    def state(self) -> State: ...

    def worker_id(self) -> int | None:
        """Changes whenever a new worker process starts; None while there is none. Constant for HTTP."""
        ...

    def stop(self) -> bool:
        """End the worker for good, a running call included. That call, those waiting and any later one raise
        WorkerError. Returns whether a worker was running. Never raises. Does nothing for HTTP."""
        ...


ConnectorFactory = Callable[[Manifest], Connector]
