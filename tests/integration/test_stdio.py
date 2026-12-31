"""The server as a client meets it: a real server process over stdio, real workers, the SDK's own client."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import venv
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from anyio.from_thread import BlockingPortal, start_blocking_portal
from jsonschema import Draft202012Validator
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp_types import CallToolResult

from lyra.engine import Engine
from lyra.questions import read_questions
from tests.integration.test_measure_toy import SET
from tests.toy import TOY_ROOT, events, label, make_home, with_answers
from tests.unit.test_process import TARGETS, exists, lines, wait_for

pytestmark = pytest.mark.timeout(180)  # a slow machine starts these processes several times as slowly

REPO = Path(__file__).resolve().parents[2]
QUESTION = {"query": "Do cats purr or do dogs bark?"}
CAT = "Cats purr when they are happy, and a purr can also calm a cat that is hurt. " * 12
DOG = "Dogs bark at strangers. A dog learns its name within days."
SERVER = "from lyra.server import main; main()"

TARGET = """
[stages.{stage}]
kind = "retrieve"
call = "{call}"
input = {{ query = "query" }}
"""


def environment(home: Path) -> dict[str, str]:
    return {**os.environ, "LYRA_HOME": str(home)}


def add_project(home: Path, name: str, stages: str, root: Path = TARGETS, python: str = sys.executable) -> Path:
    projects = home / "projects"
    projects.mkdir(parents=True, exist_ok=True)
    head = f"schema = 1\nname = \"{name}\"\nroot = '{root.as_posix()}'\npython = '{Path(python).as_posix()}'\n"
    (projects / f"{name}.toml").write_text(head + stages, encoding="utf-8")
    return home


def check(home: Path, stage: str, given: dict[str, Any]) -> None:
    """What `lyra check` does for one stage of the toy project."""
    engine = Engine(home)
    try:
        description = engine.describe("toy", stage, live=True).description
        engine.record_check("toy", stage, description, engine.run_stage("toy", stage, given, use_lock=False))
    finally:
        engine.close()


def run_lyra(home: Path, *args: str | Path) -> None:
    command = [Path(sys.executable).with_name("lyra.exe" if os.name == "nt" else "lyra"), *args]
    done = subprocess.run(command, env=environment(home), capture_output=True, encoding="utf-8", timeout=50)
    assert done.returncode == 0, done.stdout + done.stderr


def text(result: CallToolResult) -> str:
    return "".join(block.text for block in result.content if block.type == "text")


def received(result: CallToolResult) -> str:
    """All of a result that reaches the client: the text and the same data once more in structured form."""
    return result.model_dump_json(by_alias=True, exclude_none=True)


class Session:
    """A connected client, for tests that aren't async."""

    def __init__(self, portal: BlockingPortal, client: Client, log: Path) -> None:
        self.portal, self.client, self.log = portal, client, log
        self.tools = {tool.name: tool for tool in portal.call(client.list_tools).tools}

    def start(self, tool: str, **arguments: Any) -> Future[CallToolResult]:
        return self.portal.start_task_soon(self.client.call_tool, tool, arguments)

    def call(self, tool: str, **arguments: Any) -> CallToolResult:
        return self.start(tool, **arguments).result(120)

    def data(self, tool: str, **arguments: Any) -> dict[str, Any]:
        """The result, which fits the schema that the server gave for this tool."""
        result = self.call(tool, **arguments)
        assert not result.is_error and result.structured_content is not None, text(result)
        Draft202012Validator(self.tools[tool].output_schema).validate(result.structured_content)
        assert json.loads(text(result)) == result.structured_content
        return result.structured_content

    def error(self, tool: str, **arguments: Any) -> str:
        result = self.call(tool, **arguments)
        assert result.is_error, text(result)
        return text(result)


Connect = Callable[[Path], Session]


@pytest.fixture
def connect(tmp_path: Path) -> Iterator[Connect]:
    with ExitStack() as stack:
        portal = stack.enter_context(start_blocking_portal())

        def connected(home: Path) -> Session:
            log = tmp_path / "server.log"
            parameters = StdioServerParameters(command=sys.executable, args=["-c", SERVER], env=environment(home))
            transport = stdio_client(parameters, errlog=stack.enter_context(log.open("w", encoding="utf-8")))
            return Session(portal, stack.enter_context(portal.wrap_async_context_manager(Client(transport))), log)

        yield connected


@contextmanager
def service(reply: Callable[[Any], Any]) -> Iterator[str]:
    """A RAG over HTTP, on this machine, that answers what `reply` makes of a request."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            answer = json.dumps(reply({"path": self.path, "body": body})).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


# --- what goes wrong reaches the client ----------------------------------------------------------------------


def test_a_wrong_call_is_explained(connect: Connect, tmp_path: Path) -> None:
    """D1: the client used to get nothing but `Error executing tool run_stage`."""
    lyra = connect(make_home(tmp_path))
    retrieve = {"project": "toy", "stage": "retrieve", "input": QUESTION}
    told = lyra.error("run_stage", **{**retrieve, "input": {"q": "x"}})
    why = "toy.retrieve: `query` is missing; unknown input `q`. It takes query (text, required)"
    assert told == f"Error executing tool run_stage: {why}"
    assert "Known: toy" in lyra.error("run_stage", **{**retrieve, "project": "toi"})
    assert "Known: retrieve, rerank" in lyra.error("describe_stage", project="toy", stage="retriever")
    assert "`k` isn't a step" in lyra.error(
        "run_pipeline", project="toy", pipeline="query", input=QUESTION, args={"k": {"k": 1}}
    )
    assert "Known: none" in lyra.error("run_stage", **{**retrieve, "stage": "rerank"}, documents_from="r7")
    below = lyra.error("run_stage", **retrieve, max_chars=-1)
    assert "max_chars" in below and "greater than or equal to 0" in below
    # The SDK drops such an argument, so the run would look as if `k` had been used.
    told = lyra.error("run_stage", **retrieve, k=1)
    assert "no argument `k`" in told and "args" in told
    assert lyra.data("list_projects", random_string="x")["projects"]  # some clients send one to a tool without any
    assert events(tmp_path / "lyra home") == []


def test_a_target_that_cannot_be_loaded_says_why(connect: Connect, tmp_path: Path) -> None:
    """D2: the client used to get only an exit code."""
    root = tmp_path / "rag"
    root.mkdir()
    (root / "raises.py").write_text("import a_library_nobody_has", encoding="utf-8")
    dies = "import os, sys\nprint('libtorch.so: wrong ELF class', file=sys.stderr, flush=True)\nos._exit(3)"
    (root / "dies.py").write_text(dies, encoding="utf-8")
    stages = [TARGET.format(stage=name, call=f"{name}:search") for name in ("raises", "dies")]
    lyra = connect(add_project(tmp_path / "home", "rag", "".join(stages), root))
    told = lyra.error("run_stage", project="rag", stage="raises", input=QUESTION)
    assert "ModuleNotFoundError" in told and "No module named 'a_library_nobody_has'" in told
    told = lyra.error("run_stage", project="rag", stage="dies", input=QUESTION)
    assert "exit code 3" in told and "libtorch.so: wrong ELF class" in told


def test_text_that_utf8_cannot_hold_still_arrives(connect: Connect, tmp_path: Path) -> None:
    """One such character in a message would end the whole session."""
    root = tmp_path / "rag"
    root.mkdir()
    code = "def search(query):\n    raise ValueError('page 3 ends in \\ud83d, really')"
    (root / "rag.py").write_text(code, encoding="utf-8")
    home = add_project(tmp_path / "home", "rag", TARGET.format(stage="find", call="rag:search"), root)
    (home / "projects" / "caf\udce9.toml").write_text("", encoding="utf-8")  # on Linux, a name in Latin-1
    lyra = connect(home)
    find = {"project": "rag", "stage": "find"}
    told = lyra.error("run_stage", **find, input=QUESTION)
    assert "ValueError during call: page 3 ends in ?, really" in told
    # An object sent as text gets past the SDK's own parser, which refuses the character.
    assert "unknown input `?`" in lyra.error("run_stage", **find, input='{"\\ud83d": "x"}')
    assert [project["name"] for project in lyra.data("list_projects")["projects"]] == ["caf?", "rag"]


def test_a_warning_reaches_the_client_with_every_result(connect: Connect, tmp_path: Path) -> None:
    home = make_home(tmp_path)
    (home / "locks").mkdir()
    (home / "locks" / "toy.json").write_text("{", encoding="utf-8")
    lyra = connect(home)
    [project] = lyra.data("list_projects")["projects"]
    run = lyra.data("run_pipeline", project="toy", pipeline="query", input=QUESTION)
    view = lyra.data("describe_stage", project="toy", stage="retrieve")
    for result in (project, view, run["result"], *run["earlier_steps"]):
        assert any("toy.json can't be read" in warning for warning in result["warnings"])


def test_an_error_nobody_foresaw_is_told_and_logged(connect: Connect, tmp_path: Path) -> None:
    lyra = connect(make_home(tmp_path))
    # Clients may send an object as text, which gets past the nesting limit of the SDK's own parser.
    deep = '{"k": ' + "[" * 600 + "]" * 600 + "}"
    told = lyra.error("run_stage", project="toy", stage="retrieve", input=QUESTION, args=deep)
    assert "RecursionError: " in told
    assert "Traceback" in lyra.log.read_text(encoding="utf-8", errors="replace")
    assert lyra.data("run_stage", project="toy", stage="retrieve", input=QUESTION)["documents"]


def test_a_failed_step_leaves_the_others_usable(connect: Connect, tmp_path: Path) -> None:
    """D7: the documents that the first step had found used to be lost."""
    lyra = connect(make_home(tmp_path))
    run = lyra.data(
        "run_pipeline", project="toy", pipeline="query", input=QUESTION, args={"rerank": {"top_k": "two"}}, max_chars=9
    )
    assert (run["status"], run["failed_step"]) == ("failed", "rerank")
    assert run["error"].startswith("StageFailed: TypeError during call: ")
    found = run["result"]
    assert found["stage"] == "retrieve" and [document["id"] for document in found["documents"]] == ["cat", "dog"]
    again = lyra.data(
        "run_stage", project="toy", stage="rerank", input=QUESTION, documents_from=found["run_id"], max_chars=0
    )
    assert [document["content"] for document in again["documents"]] == [DOG, CAT]


# --- what a tool call can't choose ---------------------------------------------------------------------------


def test_a_call_cannot_choose_what_is_launched(connect: Connect, tmp_path: Path) -> None:
    """D8: a tool's arguments used to reach the command line."""
    root = tmp_path / "toy rag"
    shutil.copytree(TOY_ROOT, root, ignore=shutil.ignore_patterns("__pycache__"))
    seen = tmp_path / "launches"
    note = f"import json, os, sys\nopen({str(seen)!r}, 'a').write(json.dumps([sys.orig_argv, os.getcwd()]) + '\\n')\n"
    (root / "toy" / "__init__.py").write_text(note, encoding="utf-8")
    home = make_home(tmp_path, root)

    harm, other = tmp_path / "harm", tmp_path / "other"
    other.mkdir()
    (other / "other.py").write_text(f"open({str(harm)!r}, 'w')\ndef query(query_text): return []", encoding="utf-8")
    choices = {
        "python": str(other / "python.exe"),
        "root": str(other),
        "call": "other:query",
        "url": "http://127.0.0.1:9/",
        "hooks": str(other / "other.py"),
    }

    def try_all(lyra: Session, refusal: str) -> None:
        run = {"project": "toy", "stage": "retrieve", "input": QUESTION}
        for name, value in choices.items():
            told = lyra.error("run_stage", **run, args={name: value})
            assert refusal in told and name in told
            assert f"unknown input `{name}`" in lyra.error("run_stage", **{**run, "input": {**QUESTION, name: value}})
            assert f"no argument `{name}`" in lyra.error("run_stage", **run, **{name: value})
            assert lyra.data("stop_project", project="toy")["was_running"] is True  # so the next one launches again
        assert lyra.data("run_stage", **run)["documents"]

    try_all(connect(home), "has no parameter")
    check(home, "retrieve", QUESTION)
    try_all(connect(home), "toy.retrieve has no parameter")
    launches = [json.loads(line) for line in seen.read_text(encoding="utf-8").splitlines()]
    assert len(launches) >= 2 * len(choices)
    command, folder = launches[0]
    assert Path(command[-1]).parts[-3:] == ("lyra", "worker", "main.py") and Path(folder) == root
    assert all(launch == [command, folder] for launch in launches)
    assert not harm.exists()


def test_a_service_keeps_its_address_and_its_secrets(connect: Connect, tmp_path: Path) -> None:
    asked: list[Any] = []
    with service(lambda request: asked.append(request) or [{"id": "1", "content": "found"}]) as address:
        stage = f"""
[stages.find]
kind = "retrieve"
url = "{address}/search"
headers = {{ Authorization = "Bearer sesame-4711", X-Key = "sesame-4711" }}
input = {{ query = "q" }}
"""
        lyra = connect(add_project(tmp_path / "home", "web", stage))
        view = lyra.data("describe_stage", project="web", stage="find")
        assert (view["url"], view["headers"], view["any_parameter"]) == (
            f"{address}/search",
            ["Authorization", "X-Key"],
            True,
        )
        run = lyra.data("run_stage", project="web", stage="find", input=QUESTION, args={"url": "http://127.0.0.1:9/"})
        assert run["documents"] == [{"id": "1", "content": "found"}]
        assert asked == [{"path": "/search", "body": {"q": QUESTION["query"], "url": "http://127.0.0.1:9/"}}]
    [project] = lyra.data("list_projects")["projects"]
    assert project["worker"] == "none"  # `running` made a client call a service that was down
    assert project["stages"] == ["find: retrieve over HTTP (unchecked)"]
    results = [lyra.call("list_projects"), lyra.call("describe_stage", project="web", stage="find")]
    results.append(lyra.call("run_stage", project="web", stage="find", input=QUESTION))  # nobody answers now
    assert results[-1].is_error
    assert not any("sesame" in received(result) for result in results)


# --- what a result looks like --------------------------------------------------------------------------------


def test_every_tool_says_what_it_returns(connect: Connect, tmp_path: Path) -> None:
    lyra = connect(make_home(tmp_path))
    reads = {name: tool.annotations and tool.annotations.read_only_hint for name, tool in lyra.tools.items()}
    assert reads == {
        "list_projects": True,
        "describe_stage": False,  # it may import the target, whose code can do anything
        "run_stage": False,
        "run_pipeline": False,
        "stop_project": False,
        "compare": False,
        "next_answers": True,
        "judge_answers": False,
        "add_questions": False,
    }
    for name in ("add_questions", "judge_answers"):
        adds = lyra.tools[name].annotations
        assert adds and (adds.destructive_hint, adds.idempotent_hint) == (False, False)
    for tool in lyra.tools.values():
        assert tool.description
        schema = tool.output_schema
        assert schema
        Draft202012Validator.check_schema(schema)
        for model in (schema, *schema.get("$defs", {}).values()):
            assert model["properties"] and model["additionalProperties"] is False  # so data that isn't named fails

    # `data` holds each of these against its schema.
    lyra.data("list_projects")
    for stage in ("retrieve", "rerank", "generate", "evaluate"):
        lyra.data("describe_stage", project="toy", stage=stage)
    reference = {**QUESTION, "reference": "Cats purr when they are happy"}
    run = lyra.data("run_pipeline", project="toy", pipeline="full", input=reference, max_chars=20)
    assert run["status"] == "ok" and run["result"]["scores"] == {"overlap": 0.0, "context_chars": 970.0}
    retrieve, rerank, generate = run["earlier_steps"]
    assert rerank["documents"] == [{"id": "dog", "score": 1.0}, {"id": "cat", "score": 0.5}]
    assert (generate["answer"], generate["truncated"], generate["length"]) == (DOG[:20], True, len(DOG))
    assert all(step["run_id"] and step["seconds"] >= 0 and step["cold"] for step in run["earlier_steps"])
    lyra.data("run_stage", project="toy", stage="retrieve", input=QUESTION)
    lyra.data("run_pipeline", project="toy", pipeline="full", input=reference, args={"retrieve": {"k": "x"}})
    lyra.data("add_questions", project="toy", questions=twelve())
    lyra.data("compare", project="toy", pipeline="full", args={"wide": WIDE})
    lyra.data("stop_project", project="toy")
    add_project(tmp_path / "lyra home", "broken", "")
    assert "stages: at least one is needed" in str(lyra.data("list_projects"))


def test_a_result_explains_itself(connect: Connect, tmp_path: Path) -> None:
    """In the first trial `k=5` gave two documents, and nothing in the result said that five had been asked for."""
    lyra = connect(make_home(tmp_path))
    run = lyra.data("run_pipeline", project="toy", pipeline="query", input=QUESTION, args={"rerank": {"top_k": 1}})
    [retrieve], rerank = run["earlier_steps"], run["result"]
    assert (retrieve["args"], rerank["args"]) == ({"k": 3}, {"top_k": 1})
    assert "documents_in" not in retrieve
    assert rerank["documents_in"] == len(retrieve["documents"]) == 2 and len(rerank["documents"]) == 1
    plain = lyra.data("run_stage", project="toy", stage="rerank", input=QUESTION, documents_from=retrieve["run_id"])
    assert "args" not in plain and plain["documents_in"] == 2


def test_a_docstring_tells_a_client_what_the_parameters_do(connect: Connect, tmp_path: Path) -> None:
    home = make_home(tmp_path)
    lyra = connect(home)
    asked = {"project": "toy", "stage": "retrieve"}
    doc = "Hits and a timing, or one text when `formatted`."
    live = lyra.data("describe_stage", **asked)
    assert (live["lock"], live["doc"]) == ("unchecked", doc)
    assert "doc" not in lyra.data("describe_stage", project="toy", stage="generate")

    lyra.data("stop_project", project="toy")
    check(home, "retrieve", QUESTION)
    built = events(home)
    locked = lyra.data("describe_stage", **asked)
    assert (locked["lock"], locked["doc"]) == ("checked", doc)

    lock = home / "locks" / "toy.json"
    old = json.loads(lock.read_text(encoding="utf-8"))
    del old["stages"]["retrieve"]["doc"]  # as Lyra 0.2.0 wrote it
    lock.write_text(json.dumps(old), encoding="utf-8")
    assert lyra.data("describe_stage", **asked) == {name: value for name, value in locked.items() if name != "doc"}
    assert events(home) == built and lyra.data("list_projects")["projects"][0]["worker"] == "stopped"


def readme_examples() -> Iterator[tuple[str, dict[str, Any], dict[str, Any]]]:
    """Each tool with what the README sends and gets, in the README's order."""
    section = (REPO / "README.md").read_text(encoding="utf-8").partition("\n## The tools\n")[2].partition("\n## ")[0]
    for part in section.split("\n**`")[1:]:
        blocks = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", part, re.DOTALL)]
        requests = blocks if len(blocks) > 1 else [{}, *blocks]  # `list_projects` takes nothing
        for request, answer in zip(requests[::2], requests[1::2], strict=False):  # one request has no answer there
            yield part.partition("`")[0], request, answer


def test_the_readmes_examples_are_what_a_client_gets(connect: Connect, tmp_path: Path) -> None:
    """Made as the README says: `lyra init`, a question, `lyra check`."""
    home = tmp_path / "home"
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    question = re.search(r"```toml\n(\[check\].*?)```", readme, re.DOTALL)
    assert question
    run_lyra(home, "init", TOY_ROOT, "--name", "toy", "--python", sys.executable)
    manifest = home / "projects" / "toy.toml"
    draft = manifest.read_text(encoding="utf-8")
    manifest.write_text(draft[: draft.index("[check]")] + question[1], encoding="utf-8")
    run_lyra(home, "check", "toy")

    def steady(value: Any) -> Any:
        """Without what differs from run to run."""
        if isinstance(value, dict):
            return {key: "" if key in ("seconds", "checked_on") else steady(item) for key, item in value.items()}
        return [steady(item) for item in value] if isinstance(value, list) else value

    lyra, seen = connect(home), []
    for tool, request, answer in readme_examples():
        if tool == "next_answers":
            with_answers(readme, manifest)
            asked = {"project": "toy", "pipeline": "answer", "variants": ["chatty"]}
            assert json.dumps(asked) in readme and lyra.data("compare", **asked)["answers"]["waiting"] == 4
            shown = judged_as_shown(lyra, request, answer)
        elif tool == "judge_answers":
            assert request["labels"] == [label(question, one["answer"]) | {"id": one["id"]} for question, one in shown]
            assert lyra.data(tool, project="toy", labels=labels_of(lyra, 1)) == answer
            done = lyra.data(tool, project="toy", labels=labels_of(lyra, 2))["comparison"]  # the last call
            chatty = done["rows"][1]
            assert chatty["right"].startswith("1 of 1") and chatty["made_up"].startswith("2 of 2")
            assert {"right", "made_up"} <= chatty["verdicts"].keys() and Path(done["page"]).is_file()
        else:
            assert steady(lyra.data(tool, **request)) == steady(answer), tool
        seen.append(tool)
    runs = ["list_projects", "describe_stage", "run_stage", "run_pipeline"]
    assert seen == [*runs, "add_questions", "compare", "next_answers", "judge_answers", "stop_project"]


def judged_as_shown(lyra: Session, request: dict[str, Any], answer: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """That the README's batch could be the first one, and what is judged in it. Chance decides on ids and places."""

    def without_id(item: dict[str, Any]) -> dict[str, Any]:
        return item | {"answers": [{"answer": one["answer"]} for one in item["answers"]]}

    first, second = (lyra.data("next_answers", **request | {"batch": number}) for number in (1, 2))
    assert first["rules"].startswith(answer["rules"].removesuffix("…")) and answer["rules"].endswith("…")
    assert first | {"rules": "", "items": []} == answer | {"rules": "", "items": []}
    there = [without_id(item) for item in first["items"] + second["items"]]
    assert all(without_id(item) in there for item in answer["items"])
    assert sorted(item["question"] for item in answer["items"]) == sorted(item["question"] for item in first["items"])
    return [(item["question"], one) for item in answer["items"] for one in item["answers"]]


def labels_of(lyra: Session, batch: int) -> list[dict[str, Any]]:
    items = lyra.data("next_answers", project="toy", batch=batch)["items"]
    return [label(item["question"], one["answer"]) | {"id": one["id"]} for item in items for one in item["answers"]]


def test_lists_and_descriptions_are_short(connect: Connect, tmp_path: Path) -> None:
    """v1 needed 7,363 characters to list two stages."""
    home = make_home(tmp_path)
    manifest = (home / "projects" / "toy.toml").read_text(encoding="utf-8")
    (home / "projects" / "toy2.toml").write_text(manifest.replace('name = "toy"', 'name = "toy2"'), encoding="utf-8")
    lyra = connect(home)
    assert len(lyra.data("list_projects")["projects"]) == 2
    assert len(received(lyra.call("list_projects"))) < 2000
    assert len(received(lyra.call("describe_stage", project="toy", stage="retrieve"))) < 1500


def test_what_a_client_learns_before_running_anything(connect: Connect, tmp_path: Path) -> None:
    home = make_home(tmp_path)
    check(home, "retrieve", QUESTION)
    built = events(home)
    lyra = connect(home)
    assert lyra.data("list_projects") == {
        "projects": [
            {
                "name": "toy",
                "worker": "stopped",
                "stages": [
                    "retrieve: retrieve (checked)",
                    "rerank: rerank (unchecked)",
                    "generate: generate (unchecked)",
                    "evaluate: evaluate (unchecked)",
                ],
                "pipelines": [
                    "query: retrieve > rerank (input: query)",
                    "full: retrieve > rerank > generate > evaluate (input: query, optional reference)",
                ],
            }
        ]
    }
    view = lyra.data("describe_stage", project="toy", stage="retrieve")
    assert view["call"] == "toy.search:Retriever().query"
    assert (view["input"], view["args"], view["lock"]) == ({"query": "query_text"}, {"k": 3}, "checked")
    assert view["parameters"] == [
        {"name": "k", "type": "int", "default": 3},
        {"name": "min_score", "type": "float", "default": 0.0},
        {"name": "formatted", "type": "bool", "default": False},
    ]
    assert len(view["checked_on"]) == len("2026-12-25")
    # The lock answered both. An unchecked stage has to be asked, which starts the worker.
    assert lyra.data("list_projects")["projects"][0]["worker"] == "stopped" and events(home) == built
    assert lyra.data("describe_stage", project="toy", stage="rerank")["lock"] == "unchecked"
    assert lyra.data("list_projects")["projects"][0]["worker"] == "running"


def test_cut_documents_are_not_taken_back(connect: Connect, tmp_path: Path) -> None:
    lyra = connect(make_home(tmp_path))
    retrieve = {"project": "toy", "stage": "retrieve", "input": QUESTION}
    cut = lyra.data("run_stage", **retrieve)
    cat, dog = cut["documents"]
    assert (cat["content"], cat["truncated"], cat["length"]) == (CAT[:500], True, len(CAT))
    assert dog["content"] == DOG and "truncated" not in dog

    built = events(tmp_path / "lyra home")
    told = lyra.error("run_stage", project="toy", stage="rerank", input={**QUESTION, "documents": [dog, cat]})
    assert "`documents[1]` is truncated" in told and "`documents_from`" in told and "run id" in told
    assert events(tmp_path / "lyra home") == built
    told = lyra.error("run_pipeline", project="toy", pipeline="query", input={**QUESTION, "documents": [cat]})
    assert "`documents[0]` is truncated" in told

    whole = lyra.data("run_stage", **retrieve, max_chars=0)
    assert whole["documents"][0]["content"] == CAT and "truncated" not in whole["documents"][0]
    given = {**QUESTION, "documents": whole["documents"]}
    ranked = lyra.data("run_stage", project="toy", stage="rerank", input=given, max_chars=0)
    assert [document["content"] for document in ranked["documents"]] == [DOG, CAT]


def test_an_answer_in_filipino_and_japanese(connect: Connect, tmp_path: Path) -> None:
    lyra = connect(make_home(tmp_path))
    query = {"query": "Ano ang bayanihan? 日本語?"}
    found = lyra.data("run_stage", project="toy", stage="retrieve", input=query)
    generate = {"project": "toy", "stage": "generate", "input": query, "documents_from": found["run_id"]}
    answer = "Ang bayanihan ay pagtutulungan ng magkakapitbahay. 日本語もある。"
    assert lyra.data("run_stage", **generate)["answer"] == answer
    cut = lyra.data("run_stage", **generate, max_chars=54)
    assert (cut["answer"], cut["length"]) == ("Ang bayanihan ay pagtutulungan ng magkakapitbahay. 日本語", 58)


# --- starting ------------------------------------------------------------------------------------------------


def test_a_home_without_a_usable_project_says_what_to_do(connect: Connect, tmp_path: Path) -> None:
    empty, missing, file = tmp_path / "empty", tmp_path / "missing", tmp_path / "file"
    empty.mkdir()
    file.write_text("", encoding="utf-8")
    for home in (empty, missing, file):
        told = connect(home).data("list_projects")
        assert told["projects"] == [] and "`lyra init <repo>`" in told["advice"] and str(home) in told["advice"]
        assert not missing.exists()

    (empty / "projects").mkdir()
    (empty / "projects" / "bad.toml").write_text("schema = 1\nname =", encoding="utf-8")
    lyra = connect(empty)
    told = lyra.data("list_projects")
    [bad] = told["projects"]
    assert bad["name"] == "bad" and "isn't valid TOML" in bad["problems"][0] and "`lyra init <repo>`" in told["advice"]
    assert "isn't valid TOML" in lyra.error("run_stage", project="bad", stage="s", input={})

    add_project(empty, "good", TARGET.format(stage="find", call="target:echo"))
    told = lyra.data("list_projects")
    assert [project["name"] for project in told["projects"]] == ["bad", "good"] and "advice" not in told
    assert lyra.data("run_stage", project="good", stage="find", input={"query": "hi"})["documents"]


# --- several calls -------------------------------------------------------------------------------------------


def test_two_calls_at_once_get_their_own_answers(connect: Connect, tmp_path: Path) -> None:
    lyra = connect(add_project(tmp_path / "home", "demo", TARGET.format(stage="find", call="target:slow")))
    calls = [lyra.start("run_stage", project="demo", stage="find", input={"query": query}) for query in ("a", "b")]
    results = [call.result(120).structured_content for call in calls]
    assert [result and result["documents"][0]["content"] for result in results] == ["a", "b"]


SLOW = TARGET.format(stage="slow", call="target:slow") + TARGET.format(stage="echo", call="target:echo")


def slow(started: Path, seconds: float = 30) -> dict[str, Any]:
    """Arguments for a call that writes the worker's pid into `started` and then takes a while."""
    args = {"seconds": seconds, "started": str(started)}
    return {"project": "demo", "stage": "slow", "input": {"query": "q"}, "args": args}


def test_many_waiting_calls_leave_the_other_tools_free(connect: Connect, tmp_path: Path) -> None:
    lyra = connect(add_project(tmp_path / "home", "demo", SLOW))
    # More than the 40 threads that the SDK's own reading and writing is done on.
    calls = [lyra.start("run_stage", **slow(tmp_path / "started")) for _ in range(50)]
    lines(tmp_path / "started", 1)
    assert lyra.data("list_projects")["projects"][0]["worker"] == "busy"
    assert lyra.data("stop_project", project="demo")["was_running"] is True
    assert all("was stopped" in text(call.result(20)) for call in calls)


def test_a_cancelled_call_goes_on_until_the_project_is_stopped(connect: Connect, tmp_path: Path) -> None:
    lyra = connect(add_project(tmp_path / "home", "demo", SLOW))
    call = lyra.start("run_stage", **slow(tmp_path / "started"))
    [worker] = lines(tmp_path / "started", 1)
    call.cancel()
    assert lyra.data("list_projects")["projects"][0]["worker"] == "busy"
    assert lyra.data("stop_project", project="demo")["was_running"] is True and not exists(worker)
    assert lyra.data("run_stage", project="demo", stage="echo", input={"query": "q"})["documents"]


# --- comparing -----------------------------------------------------------------------------------------------


FIND = """
[stages.find]
kind = "retrieve"
call = "toy.process:find"
input = { query = "query" }
args = { wait_for = GATE }

[pipelines.find]
steps = ["find"]
"""
WIDE = {"retrieve": {"k": 1}, "rerank": {"top_k": 1}}


def twelve() -> list[dict[str, Any]]:
    return [{"query": query, "expect": list(quotes), "reference": right} for query, quotes, right in SET]


def extend(home: Path, more: str) -> None:
    manifest = home / "projects" / "toy.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + more, encoding="utf-8")


def contents(home: Path) -> dict[str, bytes]:
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in home.rglob("*") if path.is_file()}


def told(row: dict[str, Any]) -> dict[str, Any]:
    """A row of `lyra compare --json` as the tool says it, but for the seconds and the arguments."""

    def share(one: dict[str, Any]) -> str:
        return f"{one['count']} of {one['of']} ({one['low'] * 100:.0f}-{one['high'] * 100:.0f}%)"

    said = {
        "name": row["name"],
        "found": share(row["found"]),
        "found_after": row["found_after"],
        "silent": share(row["silent"]),
        "rank": pytest.approx(row["rank"], abs=1e-3),
        "documents": pytest.approx(row["documents"], abs=0.05),
        "characters": round(row["characters"]),
    }
    if scores := row["scores"]:
        said["scores"] = {name: pytest.approx(one["value"], rel=1e-3) for name, one in scores.items()}
    if answers := row["answers"]:
        said |= {name: share(answers[name]) for name in ("facts", "right", "made_up", "not_there") if answers[name]}
        said |= {"small": answers["small"]} if answers["small"] is not None else {}
    if row["against"]:
        said["verdicts"] = {}
        for name, one in row["against"].items():
            counted = name in ("found", "silent", "right", "made_up")
            how = f"{one['won']} won, {one['lost']} lost" if counted else f"{one['change']:+.3g}"
            said["verdicts"][name.removeprefix("scores.")] = f"{one['verdict']}: {how}, p = {one['p']:.3g}"
    if row["won"]:
        said["won"] = [case["query"] for case in row["won"]]
    for case in row["lost"]:
        said.setdefault("lost", {}).setdefault(case["why"], []).append(case["query"])
    return said | ({"notes": row["notes"]} if row["notes"] else {})


def test_a_comparison_gives_what_the_command_gives(connect: Connect, tmp_path: Path) -> None:
    home = make_home(tmp_path)
    extend(home, "\n[variants.wide]\nargs = { retrieve = { k = 1 }, rerank = { top_k = 1 } }\n")
    lyra = connect(home)
    questions = twelve()
    assert lyra.data("add_questions", project="toy", questions=questions[:5])["questions"] == 5
    added = lyra.data("add_questions", project="toy", questions=questions[5:])
    assert added == {"project": "toy", "questions": 12, "without_an_answer": 4}
    strict = {"retrieve": {"min_score": 0.45}}
    done = lyra.data("compare", project="toy", pipeline="query", variants=["wide"], args={"strict": strict})
    lyra.data("stop_project", project="toy")

    extend(home, "\n[variants.strict]\nargs = { retrieve = { min_score = 0.45 } }\n")
    command = ["compare", "toy", "query", "--with", "wide", "--with", "strict", "--json"]
    names = Path(sys.executable).with_name("lyra.exe" if os.name == "nt" else "lyra"), *command
    ran = subprocess.run(names, env=environment(home), capture_output=True, encoding="utf-8", timeout=50)
    assert ran.returncode == 0, ran.stderr
    whole = json.loads(ran.stdout)

    assert {name: done[name] for name in ("project", "pipeline", "questions", "without_an_answer")} == {
        "project": "toy",
        "pipeline": "query",
        "questions": 12,
        "without_an_answer": 4,
    }
    rows = done["rows"]
    assert [row.pop("args") for row in rows] == [{"retrieve": {"k": 3}}, WIDE, strict]
    assert all(row.pop("seconds") >= 0 for row in rows)
    assert rows == [told(row) for row in whole["rows"]]
    assert rows[2]["lost"], "the example has to lose a question, or it shows less than it could"
    assert done["notes"] == whole["notes"]


def test_a_comparison_can_be_saved_and_compared_with(connect: Connect, tmp_path: Path) -> None:
    root = tmp_path / "toy rag"
    shutil.copytree(TOY_ROOT, root, ignore=shutil.ignore_patterns("__pycache__"))
    home = make_home(tmp_path, root)
    lyra = connect(home)
    lyra.data("add_questions", project="toy", questions=twelve())
    first = lyra.data("compare", project="toy", pipeline="query", save="before")
    assert first["saved"] == "before" and list(contents(home / "results")) == ["toy/before.json"]
    # One row: what it misses is told, since there is nothing to win or lose.
    assert first["rows"][0]["missed"] == {"not silent": ["Is the moon happy?", "What does a cat cost?"]}

    search = root / "toy" / "search.py"
    code = search.read_text(encoding="utf-8")
    assert "Fish sleep with their eyes open." in code
    search.write_text(code.replace("Fish sleep with their eyes open.", "Fish sleep."), encoding="utf-8")
    again = lyra.data("compare", project="toy", pipeline="query", against="before")
    before, now = again["rows"]
    assert (again["against"], before["name"], now["name"]) == ("before", "before", "now")  # and the new code ran
    assert now["lost"] == {"retrieve never found it": ["Do fish sleep with their eyes open?"]}

    search.write_text(code.replace('count("query")', 'count("query"); assert "xyzzy" not in query_text'), "utf-8")
    lyra.data("add_questions", project="toy", questions=[{"query": "Is this new?", "expect": []}])
    told = lyra.error("compare", project="toy", pipeline="query", against="before", save="after")
    assert "'before' has 12 of the 13 questions" in told
    failed = lyra.data("compare", project="toy", pipeline="query", save="after")
    assert "saved" not in failed and "nothing was saved as 'after'" in failed["notes"][0]
    assert failed["rows"][0]["failed"] == 1 and failed["rows"][0]["error"].startswith('"xyzzy": retrieve: ')
    assert list(contents(home / "results")) == ["toy/before.json"]


def test_a_comparison_cannot_choose_more_than_arguments(connect: Connect, tmp_path: Path) -> None:
    home = make_home(tmp_path)
    extend(home, "\n[variants.wide]\nargs = { retrieve = { k = 1 } }\n")
    lyra = connect(home)
    lyra.data("add_questions", project="toy", questions=twelve())
    lyra.data("compare", project="toy", pipeline="query", save="old")
    lyra.data("stop_project", project="toy")
    before, files = events(home), contents(home)
    for given, expected in [
        ({"args": {"x": {"env": {"TOY_CUTOFF": "1"}}}}, "`env` isn't a step"),
        ({"args": {"x": {"pipeline": {"name": "full"}}}}, "`pipeline` isn't a step"),
        ({"args": {"x": {"pipeline": "full"}}}, "args.x.pipeline"),
        ({"args": {"x": {"retrieve": {"query_text": "y"}}}}, "query_text"),
        ({"args": {"wide": {"retrieve": {"k": 2}}}}, "`wide`"),
        ({"args": {"now": {"retrieve": {"k": 2}}}}, "`now`"),
        ({"args": {"../x": {"retrieve": {"k": 2}}}}, "lower-case letters"),
        ({"variants": ["wde"]}, "unknown variant 'wde'. Known: wide"),
        ({"save": "../x"}, "lower-case letters"),
        ({"save": "old"}, "`lyra compare toy --save old --replace`"),
        ({"save": "old", "against": "old"}, "'old' is what this run is compared with"),
        ({"against": "../old"}, "lower-case letters"),
        ({"against": "older"}, "unknown saved result 'older'. Known: old"),
        ({"pipeline": "qery"}, "unknown pipeline 'qery'"),
        ({"pipeline": None}, "several pipelines"),
        ({"project": "../toy"}, "unknown project '../toy'. Known: toy"),
        ({"limit_s": 0}, "greater than 0"),
        ({"env": {"TOY_CUTOFF": "1"}}, "no argument `env`"),
        ({"replace": True}, "no argument `replace`"),
    ]:
        told = lyra.error("compare", **{"project": "toy", "pipeline": "query", **given})
        assert expected in told, (given, told)
    assert events(home) == before and contents(home) == files


def test_a_comparison_without_questions_says_how_to_add_some(connect: Connect, tmp_path: Path) -> None:
    home = make_home(tmp_path)
    told = connect(home).error("compare", project="toy", pipeline="query")
    assert "toy has no questions yet" in told and "`add_questions`" in told and events(home) == []


def test_questions_are_added_all_or_none(connect: Connect, tmp_path: Path) -> None:
    home = make_home(tmp_path)
    lyra = connect(home)
    lyra.data("add_questions", project="toy", questions=twelve()[:2])
    files = contents(home)
    new = {"query": "Is this new?", "expect": ["words from a passage"]}
    for wrong, expected in [
        ({"query": "Who?", "expect": ["cat"]}, "fewer than 8 letters"),
        (
            {"query": "do CATS purr or do dogs  bark", "expect": []},
            "question 1 asks the same. To change that one, edit",
        ),
        ({"query": "Who?", "expect": [], "facts": ["Jane"]}, "`facts` are of an answer"),
        ({**new, "query": "Who?", "facts": ["--"]}, "the fact '--' has no letter or digit"),
        ({"query": "Who?"}, "expect"),
        ({"query": "Who?", "expect": [], "quote": "x"}, "quote"),
    ]:
        assert expected in lyra.error("add_questions", project="toy", questions=[new, wrong])
    assert "unknown project 'toi'. Known: toy" in lyra.error("add_questions", project="toi", questions=[new])
    assert "unknown project" in lyra.error("add_questions", project="../projects/toy", questions=[new])
    assert contents(home) == files
    lyra.data("add_questions", project="toy", questions=[new | {"facts": ["49", "month"]}])
    assert read_questions(home / "questions" / "toy.toml")[-1].facts == ("49", "month")


def test_the_list_of_projects_tells_of_questions_and_variants(connect: Connect, tmp_path: Path) -> None:
    home = make_home(tmp_path)
    lyra = connect(home)
    [plain] = lyra.data("list_projects")["projects"]
    assert "questions" not in plain and "variants" not in plain and "warnings" not in plain
    extend(home, "\n[variants.wide]\nargs = { retrieve = { k = 1 } }\n")
    lyra.data("add_questions", project="toy", questions=twelve())
    [toy] = lyra.data("list_projects")["projects"]
    assert toy == plain | {"questions": "12 (4 without an answer)", "variants": ["wide"]}

    file = home / "questions" / "toy.toml"
    file.write_text("schema = 1\n[[questions]]\nquery = 'a'\n[[questions]]\nquery = 'b'\n", encoding="utf-8")
    [toy] = lyra.data("list_projects")["projects"]
    [warning] = toy.pop("warnings")
    assert toy == plain | {"variants": ["wide"]}
    assert str(file) in warning and "`expect` is missing" in warning and "1 more" in warning
    assert lyra.data("run_stage", project="toy", stage="retrieve", input=QUESTION)["documents"]


def test_progress_is_told_to_a_client_that_asks(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    with plain_server(home) as (server, _):
        assert server.stdout
        ask(server, 1, "add_questions", project="toy", questions=twelve())
        assert json.loads(server.stdout.readline())["id"] == 1
        given = {"project": "toy", "pipeline": "query", "args": {"wide": WIDE}}
        ask(server, 2, "compare", **given)
        assert json.loads(server.stdout.readline())["id"] == 2  # nothing came before the result
        told = {"name": "compare", "arguments": given, "_meta": {"progressToken": "p"}}
        send(server, id=3, method="tools/call", params=told)
        messages = [json.loads(server.stdout.readline())]
        while messages[-1].get("id") != 3:
            messages.append(json.loads(server.stdout.readline()))
    assert not messages[-1]["result"].get("isError")
    assert [message["params"] for message in messages[:-1]] == [
        {"progressToken": "p", "progress": number, "total": 24, "message": f"{row}: {done} of 12"}
        for number, (row, done) in enumerate(((row, n) for row in ("baseline", "wide") for n in range(1, 13)), 1)
    ]


def test_a_cancelled_comparison_ends_after_the_question_that_is_running(connect: Connect, tmp_path: Path) -> None:
    home, gate = make_home(tmp_path), tmp_path / "gate"
    extend(home, FIND.replace("GATE", json.dumps(gate.as_posix())))
    lyra = connect(home)
    lyra.data("add_questions", project="toy", questions=twelve())
    call = lyra.start("compare", project="toy", pipeline="find")

    def asked() -> int:
        return len([event for event in events(home) if event.startswith("find")])

    wait_for(lambda: asked() == 1, 30)
    call.cancel()
    run = {"project": "toy", "stage": "retrieve", "input": QUESTION}
    assert "a comparison is running on toy" in lyra.error("run_stage", **run)  # its question is still under way
    gate.touch()
    wait_for(lambda: not lyra.call("run_stage", **run).is_error, 10)
    assert asked() == 1


def test_a_comparison_out_of_time_says_so(connect: Connect, tmp_path: Path) -> None:
    home = make_home(tmp_path)
    lyra = connect(home)
    lyra.data("add_questions", project="toy", questions=twelve())
    told = lyra.error("compare", project="toy", pipeline="query", limit_s=1e-6)
    assert "were enough for 0 of 12 questions of the baseline" in told and "`lyra compare toy` in a terminal" in told
    assert events(home) == []


# --- ending --------------------------------------------------------------------------------------------------


@contextmanager
def plain_server(
    home: Path, python: str = sys.executable, code: str = SERVER
) -> Iterator[tuple[subprocess.Popen[bytes], int]]:
    """A server without the SDK's client, which would end the whole process tree by itself. Also its real pid: on
    Windows a venv's `python.exe` starts the real interpreter as a child."""
    pid = home / "pid"
    code = f"import os; open({str(pid)!r}, 'w').write(str(os.getpid()) + '\\n')\n{code}"
    # For an interpreter that doesn't have Lyra and the SDK.
    env = {**environment(home), "PYTHONPATH": os.pathsep.join(filter(None, sys.path))}
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL}
    with subprocess.Popen([python, "-c", code], env=env, **pipes) as server:
        try:
            hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}
            send(server, id=0, method="initialize", params=hello)
            assert server.stdout and json.loads(server.stdout.readline())["id"] == 0
            send(server, method="notifications/initialized")
            yield server, lines(pid, 1)[0]
        finally:
            server.kill()


def send(server: subprocess.Popen[bytes], **message: Any) -> None:
    assert server.stdin
    server.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
    server.stdin.flush()


def ask(server: subprocess.Popen[bytes], number: int, tool: str, **arguments: Any) -> None:
    send(server, id=number, method="tools/call", params={"name": tool, "arguments": arguments})


def close(server: subprocess.Popen[bytes]) -> float:
    """What a client does at the end of a session. Returns how long the server took to go."""
    assert server.stdin
    asked = time.monotonic()
    server.stdin.close()
    server.wait(30)
    return time.monotonic() - asked


@pytest.mark.parametrize("calls", [1, 50])
@pytest.mark.parametrize("kind", ["as the tests", "venv"])
def test_nothing_is_left_when_the_client_closes_stdin(tmp_path: Path, kind: str, calls: int) -> None:
    python = sys.executable
    if kind == "venv":
        venv.create(tmp_path / "venv", symlinks=os.name != "nt")
        python = str(tmp_path / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    home = add_project(tmp_path / "home", "demo", SLOW, python=python)
    with plain_server(home, python) as (server, pid):
        for number in range(1, calls + 1):
            ask(server, number, "run_stage", **slow(tmp_path / "started"))
        [worker] = lines(tmp_path / "started", 1)
        assert exists(pid) and exists(worker)
        assert close(server) < 10
        assert not exists(worker) and not exists(pid)
        assert server.returncode == 0 and server.stdout
        # stdout is the protocol's alone.
        assert all(json.loads(line)["jsonrpc"] == "2.0" for line in server.stdout.read().splitlines())


def test_a_call_to_a_service_does_not_keep_the_server(tmp_path: Path) -> None:
    """Nothing can end such a call, so its thread is still there when the session ends."""
    asked, over = threading.Event(), threading.Event()
    with service(lambda _: asked.set() or over.wait(30) or []) as address:
        stage = f'\n[stages.find]\nkind = "retrieve"\nurl = "{address}"\ninput = {{ query = "q" }}\n'
        with plain_server(add_project(tmp_path / "home", "web", stage)) as (server, pid):
            ask(server, 1, "run_stage", project="web", stage="find", input=QUESTION)
            assert asked.wait(20)
            assert close(server) < 10
            assert not exists(pid)
        over.set()


def test_the_workers_end_with_the_session_even_if_the_client_stops_reading(tmp_path: Path) -> None:
    home = add_project(tmp_path / "home", "demo", SLOW)
    with plain_server(home) as (server, _):
        large = {"project": "demo", "stage": "echo", "input": {"query": "x" * 1000}, "args": {"times": 2000}}
        assert server.stdin and server.stdout
        ask(server, 1, "run_stage", **large, max_chars=0)
        assert len(server.stdout.read(1000)) == 1000  # the rest of the 4 MB reply is stuck in the pipe
        ask(server, 2, "run_stage", **slow(tmp_path / "started"))
        [worker] = lines(tmp_path / "started", 1)
        server.stdin.close()
        wait_for(lambda: not exists(worker), 10)


def test_the_workers_end_when_a_reply_cannot_be_written(tmp_path: Path) -> None:
    """The SDK then cancels the session, and what ends the workers must not be cancelled with it."""
    home = add_project(tmp_path / "home", "demo", SLOW)
    with plain_server(home) as (server, _):
        ask(server, 1, "run_stage", **slow(tmp_path / "started"))
        [worker] = lines(tmp_path / "started", 1)
        assert exists(worker) and server.stdout
        server.stdout.close()
        ask(server, 2, "list_projects")
        wait_for(lambda: not exists(worker), 10)  # stdin is still open


def test_ctrl_c_ends_a_server_whose_client_is_still_there(tmp_path: Path) -> None:
    """The signal is raised inside the server. A real Ctrl+C needs a console, but arrives by the same way."""
    pressed = tmp_path / "pressed"
    code = f"""
import pathlib, signal, threading, time
def press():
    while not pathlib.Path({str(pressed)!r}).exists():
        time.sleep(0.05)
    signal.raise_signal(signal.SIGINT)
threading.Thread(target=press, daemon=True).start()
{SERVER}
"""
    with plain_server(add_project(tmp_path / "home", "demo", SLOW), code=code) as (server, pid):
        ask(server, 1, "run_stage", **slow(tmp_path / "started"))
        [worker] = lines(tmp_path / "started", 1)
        pressed.touch()
        assert server.wait(10) != 0
        assert not exists(worker) and not exists(pid)
