"""The MCP server: five tools over stdio, each a call of the engine."""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator, Callable
from concurrent import futures
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any

import anyio
import anyio.to_thread
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from lyra.engine import Engine
from lyra.errors import InputError, LyraError
from lyra.mcp_models import PipelineResult, ProjectInfo, ProjectList, StageInfo, StageResult, Stopped

logger = logging.getLogger(__name__)

INSTRUCTIONS = """Lyra runs the stages of RAG projects on this machine (retrieve, rerank, generate, evaluate), each \
in its project's own Python. Start with `list_projects`: the other tools take the names it gives."""

READS = ToolAnnotations(read_only_hint=True, idempotent_hint=True)
RUNS = ToolAnnotations(read_only_hint=False)  # Lyra can't know what a target does
LOADS = ToolAnnotations(read_only_hint=False, idempotent_hint=True)  # nor what importing it does
STOPS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

MaxChars = Annotated[
    int, Field(ge=0, description="Longer documents, metadata values and answers are cut to this. 0: nothing is cut.")
]
Input = Annotated[
    dict[str, Any],
    Field(
        description="`query`, `answer` and `reference` are text, `documents` a list of {id, content, score, metadata}. "
        "Never pass on text marked `truncated`."
    ),
]


class _Server(MCPServer):
    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        """The SDK drops an argument that a tool doesn't have, and the result would look as if it had been used."""
        for tool in await self.list_tools():
            known = tool.input_schema["properties"]
            unknown = [f"`{argument}`" for argument in arguments if argument not in known]
            if tool.name == name and known and unknown:  # some clients always send one to a tool that has none
                raise ToolError(_sendable(f"{name} has no argument {', '.join(unknown)}. It takes {', '.join(known)}"))
        return await super().call_tool(name, arguments, context)


def build(engine: Engine) -> MCPServer:
    @asynccontextmanager
    async def session(_: MCPServer) -> AsyncIterator[None]:
        try:
            yield
        finally:
            with anyio.CancelScope(shield=True):  # a reply that can't be written cancels the session
                await _on_a_thread(engine.close)

    server = _Server(
        "lyra", instructions=INSTRUCTIONS, version=version("lyra-mcp"), lifespan=session, log_level="WARNING"
    )

    @server.tool(annotations=READS)
    async def list_projects() -> ProjectList:
        """The RAG projects Lyra can run, with their stages, pipelines and state. Call this first."""

        def look() -> ProjectList:
            found = [ProjectInfo.of(project) for project in engine.projects()]
            if any(not project.problems for project in found):
                return ProjectList(projects=found)
            fix = "Correct the problems of those listed, or let" if found else "Let"
            advice = (
                f"There is no usable project in {engine.home / 'projects'}. {fix} the user run `lyra init <repo>` in a "
                "terminal: it drafts a manifest for the RAG in that folder. `lyra check <project>` then proves it."
            )
            return ProjectList(projects=found, advice=advice)

        return await _ask(look)

    @server.tool(annotations=LOADS)
    async def describe_stage(project: str, stage: str) -> StageInfo:
        """What a stage runs and which parameters `args` can set. Look here before tuning a stage.

        Instant for a stage whose lock is `checked`. Otherwise the project's code is loaded, which can take minutes.
        """
        return await _ask(lambda: StageInfo.of(engine.describe(project, stage)))

    @server.tool(annotations=RUNS)
    async def run_stage(
        project: str,
        stage: str,
        input: Input,
        args: Annotated[
            dict[str, Any] | None,
            Field(description="Parameters for this run only, over the manifest's. `describe_stage` lists them."),
        ] = None,
        documents_from: Annotated[
            str | None, Field(description="The `run_id` of an earlier run whose documents are the input.")
        ] = None,
        max_chars: MaxChars = 500,
    ) -> StageResult:
        """Run one stage. retrieve: query -> documents. rerank: query, documents -> documents. generate: query,
        documents -> answer. evaluate: answer and what else it takes -> scores.

        To hand on documents, leave them out of `input` and give their run's `run_id` as `documents_from`: the stage
        then gets their whole text, while you see it shortened. Only recent runs are kept.

        The first call of a stage loads its models and can take minutes.
        """

        def run() -> StageResult:
            _refuse_cut(input)
            return StageResult.of(engine.run_stage(project, stage, input, args, documents_from), max_chars)

        return await _ask(run)

    @server.tool(annotations=RUNS)
    async def run_pipeline(
        project: str,
        pipeline: str,
        input: Input,
        args: Annotated[
            dict[str, dict[str, Any]] | None,
            Field(description="Parameters for this run only, by step: {step: {name: value}}."),
        ] = None,
        max_chars: MaxChars = 500,
    ) -> PipelineResult:
        """Run a pipeline: its stages in order, each fed by the ones before it. `list_projects` shows its input.

        When a step fails, `status` is `failed` and the finished steps are still there. Go on from them with
        `run_stage` and `documents_from`. The first run loads every stage's models and can take minutes.
        """

        def run() -> PipelineResult:
            _refuse_cut(input)
            return PipelineResult.of(engine.run_pipeline(project, pipeline, input, args), max_chars)

        return await _ask(run)

    @server.tool(annotations=STOPS)
    async def stop_project(project: str) -> Stopped:
        """End a project's process, which frees its memory. The next run loads the models again.

        It also ends a call that is still running. One that you cancelled goes on until it is done or stopped here.
        """
        return await _ask(lambda: Stopped(project=project, was_running=engine.stop(project)))

    return server


def _refuse_cut(input: dict[str, Any]) -> None:
    documents = input.get("documents")
    for index, document in enumerate(documents if isinstance(documents, list) else []):
        if isinstance(document, dict) and document.get("truncated"):
            raise InputError(
                f"`documents[{index}]` is truncated, so the stage would see only the start of its text. Leave "
                "`documents` out and call `run_stage` with `documents_from`, the run id of the result it came from"
            )


async def _on_a_thread[T](work: Callable[[], T]) -> T:
    # A limiter of its own: the SDK reads and writes on anyio's shared threads, which calls that wait for a busy
    # worker would use up.
    return await anyio.to_thread.run_sync(work, abandon_on_cancel=True, limiter=anyio.CapacityLimiter(1))


async def _ask[T: BaseModel](work: Callable[[], T]) -> T:
    """The result of `work`, or the error that tells the client what went wrong."""

    def run() -> T:
        result = work()
        return type(result).model_validate(_sendable(result.model_dump()))

    try:
        return await _on_a_thread(run)
    except LyraError as error:
        raise ToolError(_sendable(str(error))) from error
    except Exception as error:  # the SDK would send only the tool's name
        logger.exception("a tool failed")
        raise ToolError(_sendable(f"{type(error).__name__}: {error}")) from error


def _sendable(value: Any) -> Any:
    """With halves of surrogate pairs replaced: UTF-8 can't hold them, and a message with one is never sent."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {_sendable(key): _sendable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sendable(item) for item in value]
    return value


def _aside(work: Callable[[], None]) -> None:
    """Run it on another thread and wait in short steps, since on Windows Ctrl+C doesn't end a long wait.

    A daemon, and so is every thread it starts: a call to a service can't be ended, and mustn't keep the process alive.
    """
    done: futures.Future[None] = futures.Future()

    def run() -> None:
        try:
            work()
            done.set_result(None)
        except BaseException as error:  # noqa: BLE001 - raised again by the thread that waits
            done.set_exception(error)

    threading.Thread(target=run, daemon=True).start()
    while not done.done():
        futures.wait([done], 0.5)
    done.result()


def main(home: Path | None = None) -> None:
    """Serve over stdio until the client closes it. `None`: `LYRA_HOME`, else `~/.lyra`."""
    engine = Engine(home)
    server = build(engine)
    try:
        _aside(lambda: server.run("stdio"))
    except KeyboardInterrupt:
        _aside(engine.close)
        raise
