"""Stub from ticket 02; ticket 06 replaces it."""

from __future__ import annotations

from typing import Any

from lyra.manifest import Manifest, Stage
from lyra.models import Mapping, StageDescription, StageOutput
from lyra.runtime.connector import State


class PythonConnector:
    def __init__(self, manifest: Manifest) -> None:
        self.manifest = manifest

    def describe(self, stage: Stage) -> StageDescription:
        raise NotImplementedError

    def call(
        self, stage: Stage, input: dict[str, Any], args: dict[str, Any], mapping: Mapping, detect: bool
    ) -> StageOutput:
        raise NotImplementedError

    def state(self) -> State:
        raise NotImplementedError

    def worker_id(self) -> int | None:
        raise NotImplementedError

    def stop(self, *, after_current_call: bool = False) -> bool:
        raise NotImplementedError
