"""Lyra against the real Orion: the example in this repo, on a copy of Orion's data. `uv run pytest -m live` on a machine
where the user's own Lyra home has Orion. Orion's files and that home are only read, and the last test sees that they are
as they were.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import unicodedata
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from lyra.answers import newest_complete
from lyra.engine import Engine
from lyra.errors import StageFailed
from lyra.manifest import Manifest, lyra_home
from lyra.questions import Question, add_questions, questions_path, read_questions
from tests.unit.test_cli import LYRA

pytestmark = [pytest.mark.live, pytest.mark.timeout(1200)]
REPO = Path(__file__).resolve().parents[2]
ORACLE = REPO / "scripts" / "oracle.py"
EXAMPLE = REPO / "examples" / "orion"
NO_SUCH_MODEL = {"model": "no-such-model:latest"}
OLLAMA = "http://localhost:11434"
# Chroma builds its search graph anew in every process until there are enough passages, and each time another few can't
# be reached. So two processes of Orion itself find different passages for a fifth of the questions. This makes it keep
# the graph on the disk, in the copy, and then every process searches the same one.
SETTLE = """
import sys, chromadb
for one in chromadb.PersistentClient(path=sys.argv[1]).list_collections():
    one.modify(configuration={"hnsw": {"sync_threshold": 50}})
for one in chromadb.PersistentClient(path=sys.argv[1]).list_collections():
    one.query(query_embeddings=one.get(limit=1, include=["embeddings"])["embeddings"], n_results=1)
"""
Asked = dict[str, list[dict[str, Any]]]


# --- also for WiQAS -----------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    """With the user's own home."""
    engine = Engine()
    yield engine
    engine.close()


def usable(engine: Engine, project: str) -> Manifest:
    known = {status.name: status.manifest for status in engine.projects()}
    manifest = known.get(project)
    if manifest is None or manifest.root is None:
        pytest.skip(f"there is no usable manifest {project!r} here")
    return manifest


def through_lyra(engine: Engine, project: str) -> dict[str, Any]:
    """What the `query` pipeline returned, as the oracle reads it."""
    query = usable(engine, project).check.query
    assert query
    run = engine.run_pipeline(project, "query", {"query": query})
    assert run.status == "ok", run.error
    engine.stop(project)  # its models would take the memory that the direct call needs
    seen: dict[str, Any] = {"query": query}
    for step in run.steps:
        documents = [document.model_dump() for document in step.output.documents or []]
        seen[step.stage] = {"args": step.args, "documents": documents}
    return seen


def compared_with_the_target(manifest: Manifest, seen: dict[str, Any], folder: Path, **changed: Any) -> tuple[int, str]:
    """Call the same functions without Lyra. `changed` alters the direct call's arguments for `retrieve`."""
    retrieve = seen["retrieve"] | {"args": seen["retrieve"]["args"] | changed}
    file = folder / "lyra.json"
    file.write_text(json.dumps(seen | {"retrieve": retrieve}), encoding="utf-8")
    return oracle(manifest, file)


def oracle(manifest: Manifest, *args: Path | str) -> tuple[int, str]:
    direct = subprocess.run(
        [str(manifest.python), str(ORACLE), *map(str, args)],
        cwd=manifest.root,
        env=os.environ | manifest.env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    print(direct.stdout)
    return direct.returncode, direct.stdout + direct.stderr[-2000:]


# --- Orion --------------------------------------------------------------------------------------------------------


def state(root: Path) -> dict[str, tuple[int, int, str]]:
    """The size, the time and the hash of each file of Orion's data, of its cache and of the user's home."""
    folders = root / "data", root / "temp", lyra_home()
    files = [path for folder in folders for path in folder.rglob("*") if path.is_file()]
    seen = {str(path): (path.stat(), hashlib.sha256(path.read_bytes()).hexdigest()) for path in files}
    return {name: (stat.st_size, stat.st_mtime_ns, digest) for name, (stat, digest) in seen.items()}


def changes(root: Path) -> str:
    command = ["git", "-C", str(root), "status", "--porcelain"]
    return subprocess.run(command, capture_output=True, check=True, encoding="utf-8").stdout


@pytest.fixture(scope="module")
def own(engine: Engine) -> Iterator[tuple[Path, dict[str, tuple[int, int, str]], str]]:
    """Where Orion is, and the state of everything of the user's before the first call."""
    root = usable(engine, "orion").root
    assert root
    if not (root / "data" / "chroma-data").is_dir():
        pytest.skip("Orion has no index here")
    yield root, state(root), changes(root)


@pytest.fixture(scope="module")
def home(engine: Engine, own: tuple[Path, Any, Any], tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A Lyra home with the example from this repo, which has the way to a copy of Orion's data filled in."""
    home, data = tmp_path_factory.mktemp("home"), tmp_path_factory.mktemp("orion") / "data"
    shutil.copytree(own[0] / "data", data)
    python = usable(engine, "orion").python
    subprocess.run([str(python), "-c", SETTLE, str(data / "chroma-data")], check=True, timeout=300)
    env = {
        "ORION_DATA_DIR": data,
        "ORION_VECTORSTORE_PERSIST_DIRECTORY": data / "chroma-data",
        "ORION_STORAGE_TEMP_DIRECTORY": data / "temp",  # it keeps the embeddings of all questions there
        "TTS_CACHE_DIR": data / "tts" / "cache",
        "PYTHONDONTWRITEBYTECODE": 1,
    }
    variables = ", ".join(f"{name} = '{Path(str(value)).as_posix()}'" for name, value in env.items())
    text = (EXAMPLE / "orion.toml").read_text(encoding="utf-8")
    placeholder, hooks = 'root = "C:/path/to/Orion"\n', 'hooks = "orion_hooks.py"\n'
    assert placeholder in text and hooks in text
    text = text.replace(placeholder, f"root = '{own[0].as_posix()}'\n")
    text = text.replace(hooks, f"{hooks}env = {{ {variables} }}\n")
    (home / "projects").mkdir()
    (home / "projects" / "orion.toml").write_text(text, encoding="utf-8")
    shutil.copy(EXAMPLE / "orion_hooks.py", home / "projects")
    if (questions := questions_path(lyra_home(), "orion")).exists():
        (home / "questions").mkdir()
        shutil.copy(questions, home / "questions")
    return home


@pytest.fixture(scope="module")
def orion(home: Path) -> Iterator[Engine]:
    engine = Engine(home)
    yield engine
    engine.close()


@pytest.fixture(scope="module")
def questions(home: Path) -> list[Question]:
    found = read_questions(questions_path(home, "orion"))
    if not found:
        pytest.skip("Orion has no questions here")
    return found


@pytest.fixture(scope="module")
def ollama() -> None:
    try:
        urllib.request.urlopen(f"{OLLAMA}/api/version", timeout=5).close()
    except OSError:
        pytest.skip("Ollama doesn't run here, and Orion's answers need it")


@pytest.fixture(scope="module")
def seen(orion: Engine) -> dict[str, Any]:
    return through_lyra(orion, "orion")


def test_the_results_are_the_targets_own(orion: Engine, seen: dict[str, Any], tmp_path: Path) -> None:
    code, told = compared_with_the_target(usable(orion, "orion"), seen, tmp_path)
    assert code == 0, told


def test_the_comparison_notices_another_k(orion: Engine, seen: dict[str, Any], tmp_path: Path) -> None:
    code, told = compared_with_the_target(usable(orion, "orion"), seen, tmp_path, k=2)
    assert code == 1 and "retrieve: Lyra has" in told


def test_a_model_that_is_not_installed(orion: Engine, ollama: None) -> None:
    """Orion's API answers with an apology, and its chat with nothing."""
    for prompt in ("chat", "api"):
        documents = [{"id": "1", "content": "Drylab is a device.", "score": 1.0, "metadata": {}}]
        with pytest.raises(StageFailed, match="no-such-model"):
            given = {"query": "What is Drylab?", "documents": documents}
            orion.run_stage("orion", "generate", given, NO_SUCH_MODEL | {"prompt": prompt})


@pytest.mark.parametrize("prompt", ["chat", "chat_says_so", "api"])
def test_a_real_answer_comes_with_what_the_model_was_given(orion: Engine, ollama: None, prompt: str) -> None:
    query = usable(orion, "orion").check.query
    run = orion.run_pipeline("orion", "answer", {"query": query}, {"generate": {"prompt": prompt}})
    assert run.status == "ok", run.error
    output = run.steps[-1].output
    assert output.answer and output.given
    start = r"\[\d\] " if prompt == "api" else r"\[From: .+\]\n"
    assert all(re.match(start, one) for one in output.given)


def test_every_stage_of_the_example_passes_its_check(home: Path, ollama: None) -> None:
    command = [LYRA, "check", "orion", "--home", str(home)]
    done = subprocess.run(command, capture_output=True, timeout=900, stdin=subprocess.DEVNULL)
    told = done.stdout.decode("utf-8", "replace")
    print(told)
    assert done.returncode == 0, told + done.stderr.decode("utf-8", "replace")
    assert "[From: " in told  # what the model was given is shown


def compare(home: Path, *args: str) -> bytes:
    """What `lyra compare --json` prints. The command starts processes of its own."""
    command = [LYRA, "compare", *args, "--json", "--home", str(home)]
    done = subprocess.run(command, capture_output=True, timeout=1100, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return done.stdout


@pytest.fixture(scope="module")
def comparison(orion: Engine, home: Path, questions: list[Question], tmp_path_factory: pytest.TempPathFactory) -> Path:
    orion.stop("orion")
    file = tmp_path_factory.mktemp("comparison") / "comparison.json"
    file.write_bytes(compare(home, "orion", "query", "--with", "minus_5", "--with", "minus_8"))
    return file


def test_a_comparison_has_the_numbers_of_the_target(orion: Engine, comparison: Path) -> None:
    code, told = oracle(usable(orion, "orion"), comparison, questions_path(orion.home, "orion"))
    assert code == 0, told
    rows = re.findall(r"^(\w+): \d+ of \d+ found, \d+ of \d+ silent", told, re.M)
    assert rows == ["baseline", "minus_5", "minus_8"]


def test_another_k_shows_in_the_comparison(orion: Engine, comparison: Path) -> None:
    code, told = oracle(usable(orion, "orion"), comparison, questions_path(orion.home, "orion"), "--k", "2")
    assert code == 1 and "baseline: question " in told


# --- what the model is asked --------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def notebook() -> Iterator[tuple[str, dict[str, Any]]]:
    """In the place of Ollama: a server that writes each request down, and names it in the answer."""
    messages: dict[str, Any] = {}

    class Notebook(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/api/chat", self.path
            digest = hashlib.sha256(json.dumps(body["messages"]).encode()).hexdigest()
            messages[digest] = body["messages"]
            reply = {"model": body["model"], "message": {"role": "assistant", "content": f"{digest}."}, "done": True}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(reply).encode())

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Notebook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", messages
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def noted(orion: Engine, home: Path, notebook: tuple[str, dict[str, Any]]) -> str:
    """The same project with the notebook in place of Ollama. Orion's model client looks at `OLLAMA_HOST` only."""
    orion.stop("orion")
    text, name = (home / "projects" / "orion.toml").read_text(encoding="utf-8"), "orion-notebook"
    text = text.replace('name = "orion"\n', f'name = "{name}"\n')
    text = text.replace("env = { ", f"env = {{ OLLAMA_HOST = '{notebook[0]}', ")
    text += '\n[variants.api]\nargs = { generate = { prompt = "api" } }\n'
    (home / "projects" / f"{name}.toml").write_text(text, encoding="utf-8")
    return name


def test_the_stricter_prompt_is_the_chats_and_one_paragraph_more(
    orion: Engine, noted: str, notebook: tuple[str, dict[str, Any]]
) -> None:
    documents = [
        {"id": "1", "content": "It is sold in Oslo.", "score": 1.0, "metadata": {}},
        {"id": "2", "content": "Drylab is a device.", "score": 2.0, "metadata": {}},  # Orion puts the best one first
    ]
    sent = []
    for prompt in ("chat", "chat_says_so"):
        given = {"query": "What is Drylab?", "documents": documents}
        run = orion.run_stage(noted, "generate", given, {"prompt": prompt})
        assert run.output.answer and run.output.given == [
            "[From: document]\nDrylab is a device.",
            "[From: document]\nIt is sold in Oslo.",
        ]
        sent.append(notebook[1][run.output.answer.rstrip(".")])
    (system, *others), (stricter, *same) = sent
    assert others == same and stricter["content"].startswith(system["content"] + "\n\nMOST IMPORTANT: ")


def test_what_goes_wrong_inside_orion_is_an_error(orion: Engine, noted: str) -> None:
    """Its chat would go on without the documents, and say so in the metadata only."""
    odd = [{"id": "1", "content": "Drylab is a device.", "score": 1.0, "metadata": {"source_file": 5}}]
    with pytest.raises(StageFailed, match="Orion couldn't answer: 'int' object"):
        orion.run_stage(noted, "generate", {"query": "What is Drylab?", "documents": odd})
    with pytest.raises(StageFailed, match="prompt is chat, chat_says_so or api, not 'chatty'"):
        orion.run_stage(noted, "generate", {"query": "What is Drylab?", "documents": []}, {"prompt": "chatty"})


@pytest.fixture(scope="module")
def asked(home: Path, noted: str, questions: list[Question], notebook: tuple[str, dict[str, Any]]) -> Asked:
    """What the model was asked for every question, in a comparison of the whole `answer` pipeline."""
    shutil.copy(questions_path(home, "orion"), questions_path(home, noted))
    compare(home, noted, "answer", "--with", "api")
    run, _ = newest_complete(home, noted)
    assert run
    found: Asked = {}
    for prompt, row in (("chat", "baseline"), ("api", "api")):
        found[prompt] = []
        for question in questions:
            line = run.lines[row, question.key, 1]
            assert line.answer
            sent = notebook[1].get(line.answer.rstrip("."))
            found[prompt].append({"messages": sent, "answer": line.answer, "given": run.given(line)})
    return found


def same_as_orion(orion: Engine, asked: Asked, folder: Path, questions: list[Question]) -> tuple[int, str]:
    file = folder / "asked.json"
    file.write_text(json.dumps(asked), encoding="utf-8")
    add_questions(folder / "questions.toml", questions)
    return oracle(usable(orion, "orion"), file, folder / "questions.toml", "--prompts")


def test_the_model_gets_what_orion_itself_would_give_it(
    orion: Engine, asked: Asked, questions: list[Question], tmp_path: Path
) -> None:
    code, told = same_as_orion(orion, asked, tmp_path, questions)
    assert code == 0, told
    every = f"{len(questions)} of {len(questions)} the same"
    assert re.findall(r"^(\w+): (.*), with [1-9]\d* passages", told, re.M) == [("chat", every), ("api", every)]


def test_one_line_that_is_missing_is_noticed(
    orion: Engine, asked: Asked, questions: list[Question], tmp_path: Path
) -> None:
    many = [number for number, one in enumerate(asked["chat"]) if len(one["given"]) > 1][:4]
    some = copy.deepcopy({prompt: [entries[number] for number in many] for prompt, entries in asked.items()})
    message = some["chat"][0]["messages"][-1]
    message["content"] = re.sub(r"\[From: .+\]\n", "", message["content"], count=1)
    some["chat"][1]["given"][0] = some["chat"][1]["given"][0].partition("\n")[2]
    del some["chat"][2]["given"][-1]
    some["api"][3]["given"][0] = some["api"][3]["given"][0].removeprefix("[1] ")
    code, told = same_as_orion(orion, some, tmp_path, [questions[number] for number in many])
    assert code == 1
    assert re.findall(r"^\w+: question .*", told, re.M) == [
        "chat: question 1: the model gets another message",
        "chat: question 2: `given` isn't what the message holds of the documents",
        "chat: question 3: `given` isn't what the message holds of the documents",
        "api: question 4: `given` isn't what the message holds of the documents",
    ]


# --- afterwards ---------------------------------------------------------------------------------------------------


def essence(text: str) -> str:
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text).casefold())


def test_nothing_of_the_questions_is_in_this_public_repo(questions: list[Question]) -> None:
    def leaked(text: str) -> list[str]:
        held = essence(text)
        return [secret for secret in secrets if essence(secret) in held]

    secrets = [text for one in questions for text in (one.query, *one.expect)]
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True, encoding="utf-8")
    texts = {name: (REPO / name).read_text("utf-8", "replace") for name in listed.stdout.split("\0") if name}
    evidence = texts["specs/v3/evidence/real-run.md"]
    for secret in secrets:  # put in on purpose, each is found
        assert secret in leaked(f"{evidence}\n- {secret}\n")
    assert {name: found for name, text in texts.items() if (found := leaked(text))} == {}


def test_orions_data_and_the_users_home_are_as_they_were(own: tuple[Path, Any, Any]) -> None:
    root, before, changed = own
    assert before and state(root) == before and changes(root) == changed
