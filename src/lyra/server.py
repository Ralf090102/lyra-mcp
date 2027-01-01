"""The MCP server: nine tools over stdio."""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator, Callable
from concurrent import futures
from contextlib import asynccontextmanager
from functools import partial
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any

import anyio
import anyio.from_thread
import anyio.to_thread
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from lyra.answers import Run, newest_complete, when
from lyra.engine import Engine
from lyra.errors import InputError, LyraError, ManifestError, NotFoundError
from lyra.judging import RULES, open_judging
from lyra.manifest import NAME, TAKEN, Manifest, Variant
from lyra.mcp_models import (
    AnswerLabel,
    AnswersToJudge,
    Compared,
    GivenLabel,
    Judged,
    NewQuestion,
    NextAnswers,
    PipelineResult,
    ProjectInfo,
    ProjectList,
    QuestionSet,
    StageInfo,
    StageResult,
    Stopped,
    spans,
)
from lyra.measure import MOST_RUNS, Progress, measure, show
from lyra.questions import Question, add_questions, questions_path, read_questions
from lyra.results import load, may_save, save

logger = logging.getLogger(__name__)

INSTRUCTIONS = """Lyra runs the stages of RAG projects on this machine (retrieve, rerank, generate, evaluate), each \
in its project's own Python. Start with `list_projects`: the other tools take the names it gives. `compare` asks the \
project's own questions, and says whether a change makes it better. If the project answers, the answers then wait for \
a judge, which is you: `next_answers` gives them with the rules, and `judge_answers` takes the labels. The last label \
brings the verdict."""

LIMIT_S = 1500  # Claude Code gives up on a tool that says nothing for 30 minutes, and the last question takes time too
ERROR_CHARS = 8000  # of an error: a client cuts a long one somewhere, or shows none of it

READS = ToolAnnotations(read_only_hint=True, idempotent_hint=True)
RUNS = ToolAnnotations(read_only_hint=False)  # Lyra can't know what a target does
LOADS = ToolAnnotations(read_only_hint=False, idempotent_hint=True)  # nor what importing it does
ADDS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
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
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as error:  # one with a line for each of many labels, say
            if len(told := str(error)) <= ERROR_CHARS:
                raise
            raise ToolError(f"{told[:ERROR_CHARS]}\n... and {len(told) - ERROR_CHARS} more characters") from error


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
            found = [ProjectInfo.of(project, engine.home) for project in engine.projects()]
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

    @server.tool(annotations=RUNS)
    async def compare(
        context: Context,
        project: str,
        pipeline: Annotated[
            str | None, Field(description="Can be left out if only one has a retrieve or rerank step.")
        ] = None,
        variants: Annotated[list[str] | None, Field(description="Names of variants in the manifest.")] = None,
        args: Annotated[
            dict[str, dict[str, dict[str, Any]]] | None,
            Field(description="Variants for this call only, by a name you choose: {name: {step: {parameter: value}}}."),
        ] = None,
        save: Annotated[
            str | None,
            Field(description="Keep the result of the project as it is, without the variants, by this name."),
        ] = None,
        against: Annotated[
            str | None,
            Field(description="A saved result to judge by, say from before a change to the code or the index."),
        ] = None,
        limit_s: Annotated[
            float,
            Field(
                gt=0,
                description="After so many seconds no further question is asked. If the pipeline answers, the same call "
                "then goes on where this one ended; otherwise unfinished rows are lost.",
            ),
        ] = LIMIT_S,
        runs: Annotated[
            int,
            Field(ge=1, le=MOST_RUNS, description="Answers to each question in each row. One is nearly always enough."),
        ] = 1,
        fresh: Annotated[
            bool, Field(description="Ask everything anew, and leave the answers aside that are there already.")
        ] = False,
    ) -> Compared:
        """Ask all of the project's own questions as it is and under each variant, and say what is better, worse or
        can't be told. Without variants: how good it is now, and which questions it misses.

        One question is an anecdote, so run this before you call a setting better. Put every variant you consider into
        one call: calling again and again finds a "better" by chance. p is already corrected for the number of variants
        in the call. Report each verdict as it is. `can't tell` is an answer, and no "probably" can be made of it: say
        that these questions don't show it, either way.

        If the pipeline answers, the answers have to be judged next, and `answers` says how. After that `page` is a file
        with those that decided: the user should look at it before they rely on the verdict.

        It takes the time of one run per question and row, and has the project to itself meanwhile.
        """
        rows = 1 + len({*(variants or []), *(args or {})})

        def run() -> Compared:
            return _compare(
                engine,
                project,
                pipeline,
                variants or [],
                args or {},
                save,
                against,
                limit_s,
                runs,
                fresh,
                _teller(context, rows),
            )

        return await _ask(run)

    @server.tool(annotations=READS)
    async def next_answers(
        project: str,
        batch: Annotated[
            int | None, Field(description="Its number. Left out: the first in which an answer waits.")
        ] = None,
        item: Annotated[
            str | None, Field(description="The id of one answer, judged or not, to see it with its label.")
        ] = None,
        part: Annotated[int | None, Field(description="Of the item, if its texts are too long for one result.")] = None,
    ) -> NextAnswers:
        """The answers of the newest comparison that wait for a judge, a batch at a time, with the rules to judge by.

        Read each one whole and label it with `judge_answers`. A batch is long, so if there are more than a few, share
        them out among fresh agents by their numbers. Nothing says which setting an answer comes from: don't try to
        find out.
        """
        return await _ask(lambda: _next_answers(engine, project, batch, item, part))

    @server.tool(annotations=ADDS)
    async def judge_answers(
        project: str,
        labels: list[AnswerLabel],
        by_user: Annotated[
            bool,
            Field(
                description="These labels are the user's own, and take the place of others. Only after the user has "
                "said in this conversation which answer is labelled wrong, never on your own judgement."
            ),
        ] = False,
    ) -> Judged:
        """Label answers that `next_answers` gave, by its rules. All of these, or none if one is wrong.

        It needn't be a whole batch. The call that labels the last answer returns the comparison with its verdicts.

        If the user finds a label wrong, get the answer by `next_answers` and its `item`, and label it `by_user`.
        """
        return await _ask(lambda: _judge(engine, project, labels, by_user))

    @server.tool(name="add_questions", annotations=ADDS)
    async def add(project: str, questions: list[NewQuestion]) -> QuestionSet:
        """Add to the questions that `compare` asks: all of these, or none if one is wrong. Only what the user asked for.

        Take each quote from the source document and not from a result of Lyra's: a set made of what the RAG finds can't
        show what it misses. At most one question per passage. Ask as the user would, not in the passage's words. Add
        some that the data can't answer, with an empty `expect`: a RAG should find nothing for them.
        """

        def write() -> QuestionSet:
            known = [one.name for one in engine.projects()]
            if project not in known:
                raise NotFoundError("project", project, known)
            path = questions_path(engine.home, project)
            new = [Question(one.query, tuple(one.expect), one.reference, tuple(one.facts)) for one in questions]
            add_questions(path, new)
            now = read_questions(path)
            without = sum(not question.answerable for question in now)
            return QuestionSet(project=project, questions=len(now), without_an_answer=without)

        return await _ask(write)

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


def _manifest(engine: Engine, project: str) -> Manifest:
    projects = {one.name: one for one in engine.projects()}
    if project not in projects:
        raise NotFoundError("project", project, projects)
    if manifest := projects[project].manifest:
        return manifest
    raise ManifestError(projects[project].problems)


def _compare(
    engine: Engine,
    project: str,
    pipeline: str | None,
    variants: list[str],
    args: dict[str, dict[str, dict[str, Any]]],
    save_as: str | None,
    against: str | None,
    limit_s: float,
    runs: int,
    fresh: bool,
    progress: Progress,
) -> Compared:
    manifest = _manifest(engine, project)
    asked: dict[str, Variant] = {}
    for name in variants:
        if name not in manifest.variants:
            raise NotFoundError("variant", name, manifest.variants)
        asked[name] = manifest.variants[name]
    for name, own in args.items():
        if name in TAKEN or name in manifest.variants:
            whose = "a comparison's own" if name in TAKEN else "a variant of the manifest's"
            raise InputError(f"`args`: `{name}` is {whose} name. Give your variant another one")
        if not NAME.match(name):
            raise InputError(f"`args`: a variant can't be called {name!r}: use lower-case letters, digits, `-` and `_`")
        asked[name] = Variant(args=own)
    questions = read_questions(questions_path(engine.home, project))
    if not questions:
        raise InputError(
            f"{project} has no questions yet. Add some with `add_questions`: agree with the user on what to ask, and "
            "quote the passages that answer it from the source documents"
        )
    if save_as is not None:
        may_save(engine.home, project, save_as, against=against)
    before = None if against is None else load(engine.home, project, against)
    done = measure(
        engine,
        project,
        pipeline,
        asked,
        questions,
        before=before,
        save_as=save_as,
        runs=runs,
        fresh=fresh,
        restart=save_as is not None,
        limit_s=limit_s,
        progress=progress,
    )
    saved, notes = None, []
    if save_as is not None:
        try:
            save(engine.home, project, save_as, done)
            saved = save_as
        except LyraError as error:  # what was measured is still worth having
            notes = [str(error)]
    if done.run and done.unfinished and (without := ["`save`"] * bool(saved) + ["`fresh`"] * fresh):
        notes.append(f"to go on, call this again without {' and '.join(without)}")
    return Compared.of(done, saved, notes)


def _newest(engine: Engine, project: str) -> tuple[Run, list[str]]:
    """The newest complete run, and a note if one that was begun later isn't complete."""
    run, later = newest_complete(engine.home, project)
    far = ""
    if later:
        done, of = later.there
        far = f"the comparison of {when(later.about.at)} has {done} of {of} answers. The same `compare` goes on with it"
    if run is None:
        raise InputError(f"{project} has no answers to judge: {far or '`compare` asks for them'}")
    return run, [f"these are of an older comparison, since {far}"] if far else []


def _next_answers(engine: Engine, project: str, batch: int | None, item: str | None, part: int | None) -> NextAnswers:
    _manifest(engine, project)
    if item is None and part is not None:
        raise InputError("`part` goes with `item`")
    if item is not None and batch is not None:
        raise InputError("give `batch` or `item`, not both")
    run, notes = _newest(engine, project)
    judging = open_judging(run)
    answer = partial(NextAnswers, project=project, waiting=judging.asked - judging.done, batches=spans(judging.left))
    if item is not None:
        shown = judging.show_item(item, part or 1)
        return answer(items=[AnswersToJudge.of(shown)], label=GivenLabel.of(shown.label))
    if batch is None and judging.left:
        batch = judging.left[0]
    waiting = judging.show(batch) if batch is not None else []
    if not waiting:
        what = "no answer waits for a label" if judging.all_judged else f"every answer in batch {batch} has its label"
        seen = f"`compare` as before, without `save` and `fresh`, or `lyra answers {project}` in a terminal shows"
        notes = [f"{what}. {seen} the result" if judging.all_judged else what, *notes]
        return answer(notes=notes)
    return answer(rules=RULES, batch=batch, items=[AnswersToJudge.of(one) for one in waiting], notes=notes)


def _judge(engine: Engine, project: str, labels: list[AnswerLabel], by_user: bool) -> Judged:
    # What the comparison needs is read first: a mistake there mustn't come after the labels are written.
    manifest, questions = _manifest(engine, project), read_questions(questions_path(engine.home, project))
    run, notes = _newest(engine, project)
    judging, left_out = open_judging(run).add([one.label for one in labels], by_user)
    return Judged(
        project=project,
        labelled=len(labels) - len(left_out),
        left_out=left_out,
        waiting=judging.asked - judging.done,
        batches=spans(judging.left),
        comparison=Compared.of(show(run, judging, manifest, questions, notes)) if judging.all_judged else None,
    )


def _teller(context: Context, rows: int) -> Progress:
    """Tells a client that asked how far a comparison is, and ends the comparison once the client has cancelled it."""
    begun: list[str] = []

    def tell(row: str, done: int, of: int) -> None:
        anyio.from_thread.check_cancelled()
        if row not in begun:
            begun.append(row)
        so_far = (len(begun) - 1) * of + done
        anyio.from_thread.run(context.report_progress, so_far, rows * of, f"{row}: {done} of {of}")

    return tell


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
