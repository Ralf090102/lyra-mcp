"""Lyra's own error hierarchy.

All errors a Stage.run() implementation raises should subclass StageError
(not a bare Exception), so pipeline callers can handle stage failures
uniformly regardless of what execution mechanism a given stage uses
under the hood (subprocess today; in-process or HTTP are equally valid
future implementations of the same Stage contract).
"""

from __future__ import annotations


class LyraError(Exception):
    """Base class for all Lyra-raised errors."""


class StageError(LyraError):
    """Base class for errors raised out of Stage.run()."""


class SubprocessLaunchError(StageError):
    """The subprocess could not be started at all.

    E.g. the configured interpreter or runner script doesn't exist on disk.
    """


class SubprocessTimeoutError(StageError):
    """The subprocess did not exit within the configured timeout."""


class SubprocessExitError(StageError):
    """The subprocess exited non-zero.

    A non-zero exit means the runner script crashed before it could even
    build a JSON error envelope (e.g. an import failure at the top of the
    script) — carries raw stdout/stderr for diagnostics, since there's no
    structured error to parse.
    """

    def __init__(self, message: str, *, returncode: int, stdout: str, stderr: str) -> None:
        super().__init__(message)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class SubprocessOutputError(StageError):
    """The subprocess's stdout wasn't valid JSON, or reported ok=false.

    Covers both "stdout wasn't parseable JSON at all" and "stdout was a
    well-formed {"ok": false, "error": {...}} envelope" — both mean the
    runner ran but the underlying stage work failed or the contract was
    violated (e.g. stray prints polluting stdout).
    """


class StageOutputValidationError(StageError):
    """A subprocess reported ok=true, but its `data` didn't match the
    stage's expected StageOutput schema (missing/malformed field, etc.).

    A direct StageError subclass, not nested under the Subprocess* family:
    this is a "the stage's own output contract wasn't met" concept, which
    could equally happen to a future non-subprocess Stage implementation.
    Exists specifically so Stage.run() never lets a raw
    pydantic.ValidationError escape past its documented "always raise a
    StageError subclass" contract.
    """


class PipelineError(LyraError):
    """Base class for errors raised by pipeline graph execution — structural
    or wiring problems, as opposed to StageError (a single stage's own
    execution failure). A sibling of StageError, not nested under it, for
    the same reason StageOutputValidationError isn't nested under
    Subprocess*: these are "the graph's own contract wasn't met" concepts,
    independent of how any individual stage executes.
    """


class GraphCycleError(PipelineError):
    """graph.wiring contains a stage-to-stage cycle; no valid execution
    order exists."""


class UnknownStageTypeError(PipelineError):
    """A StageSpec's `type` (or a direct registry lookup) isn't registered
    in the stage registry."""


class UnknownStageIdError(PipelineError):
    """A tool call referenced a stage_id that doesn't exist in the loaded
    graph."""


class StageWiringResolutionError(PipelineError):
    """A stage's required input field couldn't be resolved from wiring
    (no edge targets it, or the resolved value doesn't match the input
    schema) — distinct from StageOutputValidationError, which is about a
    stage's own output, not its input."""


class StageConfigValidationError(PipelineError):
    """set_stage_config / run_stage's config_override produced a config
    dict that doesn't validate against the stage's ConfigClass."""
