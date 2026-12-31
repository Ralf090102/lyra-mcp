"""The installed `lyra` command, run as a process against real workers."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from lyra.engine import KEPT_RUNS, Engine
from lyra.manifest import load_manifest
from lyra.report import number, p_value
from lyra.scan import PLACEHOLDER_QUERY
from tests.toy import TOY_ROOT, add_citing, events, make_home
from tests.unit.test_process import exists, wait_for

pytestmark = pytest.mark.timeout(240)  # some tests run the command four times, and every run starts a worker

LYRA = Path(sys.executable).with_name("lyra.exe" if os.name == "nt" else "lyra")
REPO = Path(__file__).resolve().parents[2]


def environment(home: Path) -> dict[str, str]:
    """This process's, without what would hide how `lyra` treats its own output."""
    kept = {name: value for name, value in os.environ.items() if name not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    return kept | {"LYRA_HOME": str(home)}


def lyra(home: Path, *args: str | Path) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(
        [LYRA, *args],
        env=environment(home),
        capture_output=True,
        encoding="utf-8",
        stdin=subprocess.DEVNULL,
        timeout=50,
    )
    assert "Traceback" not in done.stderr or "--debug" in args, done.stderr
    return done


TARGET = '''
import os
import subprocess
import sys
import time
from pathlib import Path


def find(query, pids, go):
    """Notes its process, one that it starts and the one that started it, then waits until the file `go` is there."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL)
    Path(pids).write_text(f"{os.getpid()} {child.pid} {os.getppid()}.", encoding="utf-8")
    while not Path(go).exists():
        time.sleep(0.01)
    return [{"id": "1", "content": "mañana 漢字\\n\\x1b[31mred\\x1b[0m"}]


def half(query):
    raise RuntimeError("half a pair: \\ud83d, and more")
'''


def start(command: list[str | Path], home: Path) -> subprocess.Popen[str]:
    """In a process group of its own, the only kind that Ctrl+Break can be sent to on Windows."""
    return subprocess.Popen(
        command,
        env=environment(home),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
    )


class Waiting:
    """A home with one project, `demo`, whose stage runs until it is let go."""

    def __init__(self, folder: Path) -> None:
        self.home, self.go, self.pids = folder / "home", folder / "go", folder / "pids"
        self.manifest = self.home / "projects" / "demo.toml"
        self.manifest.parent.mkdir(parents=True)
        (folder / "target.py").write_text(TARGET, encoding="utf-8")
        self.manifest.write_text(
            f"""schema = 1
name = "demo"
root = '{folder}'
python = '{sys.executable}'
[stages.find]
kind = "retrieve"
call = "target:find"
input = {{ query = "query" }}
args = {{ pids = '{self.pids}', go = '{self.go}' }}
[check]
query = "q"
""",
            encoding="utf-8",
        )

    def start(self, *args: str) -> subprocess.Popen[str]:
        """Returns once the target's function is running."""
        process = start([LYRA, *args], self.home)
        wait_for(lambda: self.pids.exists() and self.pids.read_text(encoding="utf-8").endswith("."), 30)
        assert all(map(exists, self.workers()))
        return process

    def workers(self) -> list[int]:
        """The interpreter that runs the target, a process that the target has started, and on Windows the `python` that
        Lyra has started, which is another."""
        interpreter, child, parent = map(int, self.pids.read_text(encoding="utf-8").rstrip(".").split())
        return [interpreter, child, parent] if os.name == "nt" else [interpreter, child]


@pytest.fixture
def waiting(tmp_path: Path) -> Iterator[Waiting]:
    waiting = Waiting(tmp_path)
    yield waiting
    waiting.go.touch()  # whatever a failed test has left running


def statuses(home: Path, project: str = "toy") -> dict[str, str]:
    """What the lock says about each stage, as the engine reads it."""
    [found] = [status for status in Engine(home).projects() if status.name == project]
    return dict(found.locks)


def entry(home: Path, stage: str) -> Any:
    return json.loads((home / "locks" / "toy.json").read_text(encoding="utf-8"))["stages"][stage]


def edit(path: Path, *changes: tuple[str, str]) -> None:
    text = path.read_text(encoding="utf-8")
    for old, new in changes:
        assert old in text
        text = text.replace(old, new)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def toy(tmp_path: Path) -> Path:
    """A copy of the toy RAG, which a test may change."""
    root = tmp_path / "Toy RAG"
    shutil.copytree(TOY_ROOT, root, ignore=shutil.ignore_patterns("__pycache__"))
    return root


# --- usage ---------------------------------------------------------------------------------------------------


def test_the_version_and_wrong_usage(tmp_path: Path) -> None:
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    told = lyra(tmp_path, "--version")
    assert (told.returncode, told.stdout.split()) == (0, ["lyra", project["version"]])
    for wrong in ([], ["chekc"], ["check", "--nope"], ["init"]):
        refused = lyra(tmp_path, *wrong)
        assert refused.returncode == 2 and "usage: lyra" in refused.stderr


# --- init ----------------------------------------------------------------------------------------------------


def test_init_drafts_a_manifest_and_says_what_comes_next(tmp_path: Path, toy: Path) -> None:
    done = lyra(tmp_path / "home", "init", toy, "--python", sys.executable)
    assert done.returncode == 0 and not done.stderr
    path = tmp_path / "home" / "projects" / "toy-rag.toml"
    manifest = load_manifest(path)
    assert manifest.stages["retrieve"].call == "toy.search:Retriever().query"
    assert manifest.check.query == PLACEHOLDER_QUERY
    assert str(path) in done.stdout and "lyra check toy-rag" in done.stdout and "[check]" in done.stdout
    # Where each choice is, and what the user has to decide.
    lines = (toy / "toy" / "search.py").read_text(encoding="utf-8").splitlines()
    for function, call in (("query", "toy.search:Retriever().query"), ("rerank", "toy.search:Reranker().rerank")):
        [number] = [n for n, line in enumerate(lines, 1) if f"def {function}(" in line]
        assert f"{call} (toy/search.py:{number})" in done.stdout
    assert "check formatted = False" in done.stdout and "Generator() seems to need config" in done.stdout


def test_init_replaces_a_manifest_only_when_forced(tmp_path: Path, toy: Path) -> None:
    first = lyra(tmp_path, "init", toy, "--name", "mine", "--python", sys.executable)
    path = tmp_path / "projects" / "mine.toml"
    path.write_text(path.read_text(encoding="utf-8") + "# edited by hand: é 日本\n", encoding="utf-8")
    edited = path.read_bytes()
    second = lyra(tmp_path, "init", toy, "--name", "mine", "--python", sys.executable)
    assert (first.returncode, second.returncode) == (0, 2)
    assert "--force" in second.stderr and str(path) in second.stderr and path.read_bytes() == edited

    forced = lyra(tmp_path, "init", toy, "--name", "mine", "--python", sys.executable, "--force")
    kept = path.with_name("mine.toml.bak")
    assert forced.returncode == 0 and str(kept) in forced.stdout
    assert kept.read_bytes() == edited and load_manifest(path).name == "mine"
    assert sorted(file.name for file in path.parent.iterdir()) == ["mine.toml", "mine.toml.bak"]

    # As after "pass --python": the first copy is the only one with the user's own edits.
    drafted = path.read_bytes()
    again = lyra(tmp_path, "init", toy, "--name", "mine", "--force")
    assert again.returncode == 0 and str(path.with_name("mine.toml.bak2")) in again.stdout
    assert kept.read_bytes() == edited and path.with_name("mine.toml.bak2").read_bytes() == drafted


def test_init_refuses_what_it_cannot_do(tmp_path: Path, toy: Path) -> None:
    nowhere = lyra(tmp_path / "home", "init", tmp_path / "gone")
    assert nowhere.returncode == 2 and "no such folder" in nowhere.stderr
    misnamed = lyra(tmp_path / "home", "init", toy, "--name", "../Toy")
    assert misnamed.returncode == 2 and "can't be a project name" in misnamed.stderr
    (tmp_path / "file").write_text("", encoding="utf-8")
    unwritable = lyra(tmp_path / "file", "init", toy)
    assert unwritable.returncode == 2 and "can't be written" in unwritable.stderr
    assert not (tmp_path / "home").exists()


def test_init_without_an_active_stage_asks_for_a_hook(tmp_path: Path) -> None:
    root = tmp_path / "needs"
    root.mkdir()
    code = "class Retriever:\n    def __init__(self, index): ...\n    def retrieve(self, query): ...\n"
    (root / "search.py").write_text(code, encoding="utf-8")
    done = lyra(tmp_path, "init", root)
    assert done.returncode == 0 and (tmp_path / "projects" / "needs.toml").is_file()
    assert "needs a hook" in done.stdout and "search.py:3" in done.stdout
    assert "Retriever() seems to need index" in done.stdout


def test_home_wins_over_the_variable(tmp_path: Path, toy: Path) -> None:
    done = lyra(tmp_path / "variable", "init", toy, "--python", sys.executable, "--home", tmp_path / "given")
    assert done.returncode == 0 and (tmp_path / "given" / "projects" / "toy-rag.toml").is_file()
    assert not (tmp_path / "variable").exists()
    assert f'lyra check toy-rag --home "{tmp_path / "given"}"' in done.stdout
    checked = lyra(tmp_path / "variable", "check", "toy-rag", "--home", tmp_path / "given")
    assert checked.returncode == 2 and "placeholder" in checked.stderr


# --- check ---------------------------------------------------------------------------------------------------


def test_a_draft_passes_once_it_has_a_question(tmp_path: Path, toy: Path) -> None:
    lyra(tmp_path, "init", toy, "--python", sys.executable)
    path = tmp_path / "projects" / "toy-rag.toml"
    refused = lyra(tmp_path, "check")
    assert refused.returncode == 2 and "placeholder" in refused.stderr and str(path) in refused.stderr
    assert statuses(tmp_path, "toy-rag")["retrieve"] == "unchecked"

    edit(path, (PLACEHOLDER_QUERY, "Do cats purr?"))
    done = lyra(tmp_path, "check")
    assert done.returncode == 0, done.stdout
    # Nothing in the draft can give the evaluator an answer.
    assert statuses(tmp_path, "toy-rag") == {"retrieve": "checked", "rerank": "checked", "evaluate": "unchecked"}
    assert "skipped" in done.stdout and "`answer`" in done.stdout and "`reference`" in done.stdout


def test_each_stage_gets_what_the_ones_before_it_returned(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    done = lyra(home, "check", "toy")
    assert done.returncode == 0 and not done.stderr, done.stdout
    assert statuses(home) == dict.fromkeys(("retrieve", "rerank", "generate", "evaluate"), "checked")
    retrieve, rerank, generate, evaluate = done.stdout.split("toy.")[1:5]
    assert "documents: 2" in retrieve and "cat" in retrieve and "0.3333" in retrieve
    assert "Cats purr when they are happy, and a purr can also calm a cat that is hurt. Cats\n" in retrieve
    assert 'id = "document_id"' in retrieve and 'content = "content"' in retrieve
    assert "documents: 2" in rerank and "dog" in rerank
    # The retriever's best document is the generator's first passage, and the evaluator sees both in full.
    assert "answer: Cats purr when they are happy" in generate and "given" not in generate
    assert "overlap = 1" in evaluate and "context_chars = 970" in evaluate
    assert all(re.search(r"ok in \d+\.\d\d s\n", stage) for stage in (retrieve, rerank, generate, evaluate))


def test_a_check_shows_what_the_model_was_given(tmp_path: Path) -> None:
    """A person has to see whether the source lines are in it, or right citations will count as made up."""
    home = make_home(tmp_path)
    add_citing(home)
    done = lyra(home, "check", "--stage", "cite")
    (given,) = [line for line in done.stdout.splitlines() if line.startswith("  given: ")]
    start = "  given: 2 texts: "
    assert given.startswith(start + "[From: cat.txt] Cats purr when they are happy") and len(given) == len(start) + 200
    assert 'given = "given"' in done.stdout
    edit(home / "projects" / "toy_hooks.py", ('"given": given}', '"given": []}'))
    assert "  given: nothing\n" in lyra(home, "check", "--stage", "cite").stdout


def test_a_check_of_many_stages_still_has_the_first_ones_documents(tmp_path: Path, toy: Path) -> None:
    """More stages than the engine keeps results of."""
    home = make_home(tmp_path, toy)
    manifest = home / "projects" / "toy.toml"
    text = manifest.read_text(encoding="utf-8")
    block = re.search(r"\[stages\.rerank\]\n.*?(?=\n\[)", text, re.DOTALL)
    assert block
    copies = [block[0].replace("[stages.rerank]", f"[stages.rerank{n}]") for n in range(KEPT_RUNS + 1)]
    manifest.write_text("\n\n".join([text, *copies]), encoding="utf-8")

    done = lyra(home, "check", "toy")

    assert done.returncode == 0, done.stdout
    assert f"{4 + KEPT_RUNS + 1} ok" in done.stdout


def test_a_new_result_shape_is_recorded_by_the_next_check(tmp_path: Path, toy: Path) -> None:
    home = make_home(tmp_path, toy)
    assert lyra(home, "check").returncode == 0
    assert entry(home, "retrieve")["mapping"]["documents"] == "0"
    edit(toy / "toy" / "search.py", ('return hits, {"total": 0.01}', 'return {"found": hits}'))
    done = lyra(home, "check")
    assert done.returncode == 0, done.stdout
    assert entry(home, "retrieve")["mapping"]["documents"] == "found"
    assert 'documents = "found"' in done.stdout

    edit(toy / "toy" / "search.py", ("self.content = content", 'self.content, self.text = content, "a title"'))
    (home / "locks" / "toy.json").write_text("{", encoding="utf-8")
    unread = lyra(home, "check")
    assert unread.returncode == 0 and "can't be read" in unread.stdout
    assert "warning: content is read from" in unread.stdout
    assert set(statuses(home).values()) == {"checked"}


def test_a_changed_docstring_is_no_change(tmp_path: Path, toy: Path) -> None:
    home = make_home(tmp_path, toy)
    assert lyra(home, "check").returncode == 0
    assert entry(home, "rerank")["doc"] == "Shorter documents first. Takes and returns dicts."
    edit(toy / "toy" / "search.py", ("Shorter documents first.", "Longer documents last."))
    same = lyra(home, "check", "--signatures")
    assert same.returncode == 0 and "4 ok" in same.stdout and same.stdout.count("ok, as in the last check\n") == 4


def test_a_changed_signature_is_named_without_a_call(tmp_path: Path, toy: Path) -> None:
    """What happened to Orion: its `query` lost a parameter, and only a failing call told. (D9)"""
    home = make_home(tmp_path, toy)
    assert lyra(home, "check").returncode == 0
    edit(home / "projects" / "toy_hooks.py", ("_generators = {}", "_generators = {}  # by model"))
    same = lyra(home, "check", "--signatures")
    assert same.returncode == 0 and "4 ok" in same.stdout
    assert "hooks have changed since" in same.stdout.partition("toy.generate")[2].partition("toy.evaluate")[0]

    edit(toy / "toy" / "search.py", ("min_score", "threshold"))
    # Up to here the check's own calls; from here on objects may be built, and nothing else.
    before = len(events(home))
    locked = entry(home, "retrieve")
    changed = lyra(home, "check", "--signatures")
    assert changed.returncode == 1 and "1 failed" in changed.stdout and "3 ok" in changed.stdout
    assert "`min_score` is gone" in changed.stdout and "`threshold` is new" in changed.stdout
    later = events(home)[before:]
    assert "build retriever" in later and all(event.startswith("build") for event in later)
    assert entry(home, "retrieve") == locked

    assert lyra(home, "check").returncode == 0
    recorded = lyra(home, "check", "--signatures")
    assert recorded.returncode == 0 and "4 ok" in recorded.stdout


def test_signatures_skips_a_stage_without_a_check_and_hides_no_trouble(tmp_path: Path, toy: Path) -> None:
    home = make_home(tmp_path, toy)
    assert lyra(home, "check", "--stage", "retrieve").returncode == 0
    partly = lyra(home, "check", "--signatures")
    assert partly.returncode == 0 and "1 ok, 3 skipped" in partly.stdout
    assert partly.stdout.count("SKIPPED: it has never been checked") == 3

    lock = home / "locks" / "toy.json"
    known = lock.read_bytes()
    lock.write_text("{", encoding="utf-8")
    unreadable = lyra(home, "check", "--signatures")
    assert unreadable.returncode == 1 and "4 failed" in unreadable.stdout and "can't be read" in unreadable.stdout

    lock.write_bytes(known)
    edit(toy / "toy" / "answer.py", ("def evaluate(", "def evaluated("))
    gone = lyra(home, "check", "--signatures")  # never checked, and it can't be called any more
    assert gone.returncode == 1 and "1 ok, 2 skipped, 1 failed" in gone.stdout


def test_a_failed_stage_keeps_its_old_entry_and_supplies_nothing(tmp_path: Path, toy: Path) -> None:
    home = make_home(tmp_path, toy)
    assert lyra(home, "check").returncode == 0
    locked = entry(home, "retrieve")
    edit(toy / "toy" / "search.py", ('count("query")', 'raise RuntimeError("the index is gone: é 漢")'))
    done = lyra(home, "check")
    assert done.returncode == 1 and "RuntimeError during call: the index is gone: é 漢" in done.stdout
    assert entry(home, "retrieve") == locked
    assert "1 failed" in done.stdout and "3 skipped" in done.stdout and "retrieve gave none" in done.stdout

    edit(home / "projects" / "toy.toml", ("[check]", '[check]\ndocuments = ["Owls turn their heads.", "Dogs bark."]'))
    done = lyra(home, "check")
    assert done.returncode == 1 and "1 failed" in done.stdout and "3 ok" in done.stdout
    assert "answer: Owls turn their heads." in done.stdout


def test_a_question_that_finds_nothing_fails(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    edit(home / "projects" / "toy.toml", ("Do cats purr or do dogs bark?", "zzz"))
    done = lyra(home, "check")
    assert done.returncode == 1 and "the check query found nothing; choose one your data answers" in done.stdout
    assert set(statuses(home).values()) == {"unchecked"}


def test_a_reranker_that_drops_everything_proves_nothing(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    mapped = 'documents = "search_results" }'
    edit(home / "projects" / "toy.toml", (mapped, mapped + "\nargs = { top_k = 0 }"))
    done = lyra(home, "check")
    assert done.returncode == 1 and "kept none of the documents" in done.stdout and "3 ok" in done.stdout
    assert statuses(home)["rerank"] == "unchecked"


BROKEN = """schema = 1
name = "other"
nope = 1
"漢 \\u001b[31mred" = 1
"""


def test_a_broken_manifest_does_not_stop_the_others(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    (home / "projects" / "broken.toml").write_text(BROKEN, encoding="utf-8")
    done = lyra(home, "check")
    assert done.returncode == 2 and "4 ok" in done.stdout
    assert "nope: unknown key" in done.stderr and "stages: at least one is needed" in done.stderr
    assert "漢" in done.stderr and "\x1b" not in done.stderr
    assert set(statuses(home).values()) == {"checked"}
    # Nobody can say whether the broken one has the stage.
    stage = lyra(home, "check", "--stage", "search")
    assert stage.returncode == 2 and "nope: unknown key" in stage.stderr and "unknown stage" not in stage.stderr
    assert "toy: it has no stage 'search'" in stage.stdout
    alone = lyra(home, "check", "toy", "--signatures")
    assert alone.returncode == 0 and not alone.stderr
    edit(home / "projects" / "toy.toml", ("Do cats purr or do dogs bark?", "zzz"))
    both = lyra(home, "check", "--stage", "retrieve")
    assert both.returncode == 2 and "1 failed" in both.stdout


def test_a_manifest_removed_during_its_check_does_not_stop_the_others(waiting: Waiting) -> None:
    later = waiting.manifest.with_name("later.toml")
    later.write_text(waiting.manifest.read_text(encoding="utf-8").replace('"demo"', '"later"'), encoding="utf-8")
    process = waiting.start("check")
    workers = waiting.workers()
    waiting.manifest.unlink()
    waiting.go.touch()
    out, err = process.communicate(timeout=50)
    assert (process.returncode, err) == (1, "") and "FAILED: unknown project 'demo'" in out and "1 ok" in out
    assert statuses(waiting.home, "later") == {"find": "checked"} and not any(map(exists, workers))


def check_while_edited(waiting: Waiting, waits_in: str) -> tuple[int, str]:
    """`lyra check`, during which the stage gets another function. The first one waits in its import or its call."""
    wait = f'find("", {str(waiting.pids)!r}, {str(waiting.go)!r})'
    code = f"""from target import find

def first(query):
    {wait if waits_in == "call" else "pass"}
    return [{{"id": "1", "content": "a"}}]

def second(query, extra=0): return [{{"id": "1", "content": "a"}}]

{wait if waits_in == "import" else ""}
"""
    (waiting.go.parent / "slow.py").write_text(code, encoding="utf-8")
    edit(waiting.manifest, ("target:find", "slow:first"), ("args = {", "# args = {"))
    process = waiting.start("check")
    edit(waiting.manifest, ("slow:first", "slow:second"))
    waiting.go.touch()
    out, _ = process.communicate(timeout=50)
    return process.returncode, out


def test_a_stage_edited_before_its_call_is_not_recorded(waiting: Waiting) -> None:
    """An entry with one version's parameters and another's result would pass for a proof of both."""
    code, out = check_while_edited(waiting, "import")
    assert code == 1 and "edited during the check" in out
    assert statuses(waiting.home, "demo") == {"find": "unchecked"}
    assert lyra(waiting.home, "check").returncode == 0
    assert lyra(waiting.home, "check", "--signatures").returncode == 0


def test_a_stage_edited_during_its_call_is_recorded_as_it_ran(waiting: Waiting) -> None:
    code, out = check_while_edited(waiting, "call")
    assert code == 0, out
    assert statuses(waiting.home, "demo") == {"find": "stale"}
    changed = lyra(waiting.home, "check", "--signatures")
    assert changed.returncode == 1 and "`extra` is new" in changed.stdout
    assert lyra(waiting.home, "check").returncode == 0
    assert lyra(waiting.home, "check", "--signatures").returncode == 0


def test_a_function_that_changes_its_own_default_can_be_checked(tmp_path: Path, toy: Path) -> None:
    home = make_home(tmp_path, toy)
    source = toy / "toy" / "search.py"
    edit(source, ("formatted: bool = False)", "formatted: bool = False, seen: list[str] = [])"))
    edit(source, ('count("query")', 'count("query")\n        seen.append(query_text)'))
    done = lyra(home, "check", "--stage", "retrieve")
    assert done.returncode == 0, done.stdout
    same = lyra(home, "check", "--stage", "retrieve", "--signatures")
    assert same.returncode == 0, same.stdout


def test_a_traceback_is_shown_when_it_leads_into_the_target(tmp_path: Path, toy: Path) -> None:
    home = make_home(tmp_path, toy)
    typos = [("Retriever().query", "Retriever().qury"), ("toy.answer:evaluate", "toy.anwser:evaluate")]
    edit(home / "projects" / "toy.toml", *typos)
    edit(toy / "toy" / "search.py", ("class Reranker:", "class Reranker:\n    broken = property(lambda self: 1 / 0)"))
    edit(home / "projects" / "toy.toml", ("Reranker().rerank", "Reranker().broken"))
    plain, debug = (lyra(home, "check", "--signatures", *more) for more in ([], ["--debug"]))
    assert plain.returncode == debug.returncode == 1
    for told in ("AttributeError during resolve", "'qury'", "ModuleNotFoundError during import", "'toy.anwser'"):
        assert told in plain.stdout
    assert plain.stdout.count('  File "') == 1 and 'search.py", line' in plain.stdout
    assert debug.stdout == plain.stdout


def test_names_that_do_not_exist(tmp_path: Path) -> None:
    empty = lyra(tmp_path, "check")
    assert empty.returncode == 2 and "lyra init" in empty.stderr and str(tmp_path) in empty.stderr
    home = make_home(tmp_path)
    project = lyra(home, "check", "toy", "tyo")
    assert project.returncode == 2 and "unknown project 'tyo'. Known: toy" in project.stderr
    stage = lyra(home, "check", "--stage", "rrank")
    assert stage.returncode == 2 and "'rrank'. Known: retrieve, rerank, generate, evaluate" in stage.stderr
    unset = lyra(home, "check", "--stage", "")  # as from a variable that is empty
    assert unset.returncode == 2 and "unknown stage ''" in unset.stderr
    assert not events(home) and not project.stdout and not stage.stdout


def test_one_stage_is_checked_with_what_supplies_it(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    done = lyra(home, "check", "toy", "toy", "--stage", "rerank")
    assert done.returncode == 0 and "1 ok" in done.stdout and "documents: 2" in done.stdout
    assert statuses(home) == {
        "retrieve": "unchecked",
        "rerank": "checked",
        "generate": "unchecked",
        "evaluate": "unchecked",
    }
    assert events(home) == ["build retriever", "query", "build reranker", "rerank"]

    edit(home / "projects" / "toy.toml", (', documents = "contexts" }', " }"))
    last = lyra(home, "check", "--stage", "evaluate")  # needs only the answer, whose stage needs the documents
    assert last.returncode == 0 and "1 ok" in last.stdout and statuses(home)["evaluate"] == "checked"
    assert "toy.retrieve, only for its result" in last.stdout and "toy.rerank" not in last.stdout

    edit(home / "projects" / "toy.toml", ("{ k = 3 }", "{ k = 3, gone = 1 }"))
    broken = lyra(home, "check", "--stage", "rerank")
    assert broken.returncode == 1 and "no parameter 'gone'" in broken.stdout


def test_which_of_two_retrievers_supplies_a_stage(tmp_path: Path) -> None:
    """The first in the file, unless a pipeline says otherwise. Never the texts under [check]."""
    home = make_home(tmp_path)
    manifest = home / "projects" / "toy.toml"
    text = manifest.read_text(encoding="utf-8")
    stages, check = text[: text.index("[pipelines.query]")], text[text.index("[check]") :]
    narrow = """[stages.narrow]
kind = "retrieve"
call = "toy.search:Retriever().query"
input = { query = "query_text" }
args = { k = 1 }
"""
    texts = 'documents = ["Owls turn their heads.", "Fish sleep.", "Dogs bark."]\n'
    manifest.write_text(stages + narrow + check + texts, encoding="utf-8")
    first_in_file = lyra(home, "check", "--stage", "rerank")
    assert first_in_file.returncode == 0 and "1 ok" in first_in_file.stdout
    assert "toy.retrieve" in first_in_file.stdout and "toy.narrow" not in first_in_file.stdout
    assert "documents: 2\n  the first: id dog" in first_in_file.stdout.partition("toy.rerank")[2]

    pipeline = '[pipelines.query]\nsteps = ["retrieve", "narrow", "rerank"]\n'
    manifest.write_text(stages + narrow + pipeline + check + texts, encoding="utf-8")
    named_by_a_pipeline = lyra(home, "check", "--stage", "rerank")
    # `narrow` comes after `rerank` in the file, and still runs before it.
    before, _, rerank = named_by_a_pipeline.stdout.partition("toy.rerank")
    assert named_by_a_pipeline.returncode == 0 and "toy.narrow" in before and "documents: 1\n" in rerank

    edit(manifest, ('"narrow", "rerank"]', '"rerank", "narrow"]'))
    named_after_it = lyra(home, "check", "--stage", "rerank")
    assert named_after_it.returncode == 0 and "toy.narrow" not in named_after_it.stdout
    assert "documents: 2\n" in named_after_it.stdout.partition("toy.rerank")[2]


def test_a_service_has_no_signature_to_compare(tmp_path: Path) -> None:
    (tmp_path / "projects").mkdir()
    manifest = 'schema = 1\nname = "api"\n[stages.search]\nkind = "retrieve"\nurl = "http://127.0.0.1:9/search"\n'
    path = tmp_path / "projects" / "api.toml"
    path.write_text(manifest + 'input = { query = "q" }\n[check]\nquery = "q"\n', encoding="utf-8")
    done = lyra(tmp_path, "check", "--signatures")
    assert done.returncode == 0 and "1 skipped" in done.stdout
    called = lyra(tmp_path, "check")
    assert called.returncode == 1 and "127.0.0.1:9" in called.stdout


# --- output and endings --------------------------------------------------------------------------------------


def test_any_text_can_be_printed(waiting: Waiting) -> None:
    waiting.go.touch()
    env = environment(waiting.home)
    if sys.platform == "win32":  # in a console of its own, whose code page is changed
        command = f'cmd /d /s /c "chcp 437 >nul && "{LYRA}" check"'
        done = subprocess.run(command, env=env, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        done = subprocess.run([LYRA, "check"], env=env | {"PYTHONIOENCODING": "ascii"}, capture_output=True)
    assert done.returncode == 0, done
    assert "mañana 漢字" in done.stdout.decode("utf-8") and b"\x1b" not in done.stdout

    edit(waiting.manifest, ("target:find", "target:half"), ("args = {", "# args = {"))
    failed = lyra(waiting.home, "check")
    assert failed.returncode == 1 and "half a pair" in failed.stdout and ", and more" in failed.stdout


def test_lyras_own_traceback_needs_debug(tmp_path: Path) -> None:
    make_home(tmp_path)
    plain, debug = (lyra(tmp_path / "lyra home", "check", "tyo", *more) for more in ([], ["--debug"]))
    assert plain.stderr.startswith("lyra: unknown project 'tyo'") and "Traceback" not in plain.stderr
    assert debug.returncode == 2 and "Traceback" in debug.stderr and plain.stderr in debug.stderr


def test_no_worker_is_left_after_a_check(waiting: Waiting, tmp_path: Path) -> None:
    later = Waiting(tmp_path / "later")
    text = later.manifest.read_text(encoding="utf-8").replace('"demo"', '"later"')
    waiting.manifest.with_name("later.toml").write_text(text, encoding="utf-8")
    process = waiting.start("check")
    waiting.go.touch()
    try:
        wait_for(lambda: later.pids.exists() and later.pids.read_text(encoding="utf-8").endswith("."), 30)
        # One project's models are gone before the next one's are loaded.
        assert not any(map(exists, waiting.workers())) and all(map(exists, later.workers()))
    finally:
        later.go.touch()  # or they would stay after a failed test
    process.communicate(timeout=50)
    assert process.returncode == 0 and not any(map(exists, later.workers()))


INTERRUPT = signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGINT
ENDINGS = [pytest.param([INTERRUPT], 130, id="once"), pytest.param([INTERRUPT] * 3, 130, id="impatiently")]
if sys.platform != "win32":
    ENDINGS.append(pytest.param([signal.SIGTERM], 143, id="terminated"))


@pytest.mark.parametrize("signals, code", ENDINGS)
def test_an_interrupted_check_leaves_no_worker(waiting: Waiting, signals: list[int], code: int) -> None:
    process = waiting.start("check")
    for signum in signals:
        process.send_signal(signum)
    out, err = process.communicate(timeout=50)
    assert (process.returncode, out.split(), err) == (code, ["demo.find"], "")
    assert not any(map(exists, waiting.workers()))
    assert statuses(waiting.home, "demo") == {"find": "unchecked"}


def test_a_reader_that_goes_away_ends_the_check(waiting: Waiting) -> None:
    """`lyra check | head -1`"""
    process = waiting.start("check")
    assert process.stdout and process.stderr
    assert process.stdout.readline() == "demo.find\n"
    process.stdout.close()
    waiting.go.touch()
    assert process.stderr.read() == ""
    assert process.wait(50) == 141 and not any(map(exists, waiting.workers()))


# --- serve ---------------------------------------------------------------------------------------------------

SERVER = """
import sys
import time
import types


def main(home):
    try:
        print(home, flush=True)
        if {fails}:
            raise RuntimeError("the client is gone")
        for _ in range(6000 if {interrupted} else 0):
            time.sleep(0.01)
    finally:
        print("stopped", flush=True)
        for _ in range(6000 if {hangs} else 0):
            time.sleep(0.01)


sys.modules["lyra.server"] = types.SimpleNamespace(main=main)
from lyra.cli import main as lyra

sys.exit(lyra())
"""


def serve(
    home: Path, *args: str, interrupted: bool = False, hangs: bool = False, fails: bool = False
) -> subprocess.Popen[str]:
    """`lyra serve` with a stand-in for `lyra.server`, which tests/integration/test_stdio.py runs for real.

    Like the real one it cleans up when it is interrupted, and may then wait for a client that says nothing.
    """
    code = SERVER.format(interrupted=interrupted, hangs=hangs, fails=fails)
    return start([sys.executable, "-c", code, "serve", *args], home)


def test_serve_runs_the_server_for_its_home(tmp_path: Path) -> None:
    given = serve(tmp_path, "--home", str(tmp_path / "given"))
    assert given.communicate(timeout=50) == (f"{tmp_path / 'given'}\nstopped\n", "") and given.returncode == 0
    default = serve(tmp_path)
    assert default.communicate(timeout=50) == ("None\nstopped\n", "") and default.returncode == 0


def test_a_server_that_fails_says_why(tmp_path: Path) -> None:
    process = serve(tmp_path, fails=True)
    out, err = process.communicate(timeout=50)
    assert (process.returncode, out) == (1, "None\nstopped\n") and "Traceback" not in err
    assert err.startswith("lyra: unexpected RuntimeError: the client is gone")


@pytest.mark.parametrize("hangs", [False, True])
def test_an_interrupted_server_cleans_up_and_ends(tmp_path: Path, hangs: bool) -> None:
    process = serve(tmp_path, interrupted=True, hangs=hangs)
    assert process.stdout and process.stdout.readline() == "None\n"
    process.send_signal(INTERRUPT)
    assert process.communicate(timeout=50) == ("stopped\n", "") and process.returncode == 130


@pytest.mark.parametrize(
    ("p", "text"),
    [
        (1.0, "p = 1"),
        (0.25, "p = 0.25"),
        (0.0078125, "p = 0.008"),
        (0.05, "p = 0.05"),
        (103 / 2048, "p = 0.0503"),  # 0.05 would look like a verdict that is missing
        (0.0004, "p < 0.001"),
    ],
)
def test_p_is_printed_on_its_side_of_the_limit(p: float, text: str) -> None:
    assert p_value(p) == text


@pytest.mark.parametrize(
    ("value", "digits", "text"),
    [
        (99.7, 2, "100"),
        (999.6, 3, "1000"),
        (98.2, 2, "98"),
        (101.0, 2, "101"),
        (0.4381, 3, "0.438"),
        (-99.7, 2, "-100"),
        (None, 2, "-"),
    ],
)
def test_a_number_in_a_table_has_no_exponent(value: float | None, digits: int, text: str) -> None:
    assert number(value, digits) == text


def test_progress_says_what_was_there(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from lyra.cli import _Progress

    monkeypatch.setattr("sys.stderr.isatty", lambda: True)
    progress = _Progress()
    for row, done in [("baseline", 5), ("baseline", 6), ("baseline", 7), ("wide", 1), ("wide", 7)]:
        progress(row, done, 7)
    said = [text.strip() for text in capsys.readouterr().err.split("\r") if text]
    assert said == [
        "baseline 5 of 7, 4 were there already",
        "baseline 6 of 7, 4 were there already",
        "baseline 7 of 7",
        "wide 1 of 7",
        "wide 7 of 7",
    ]
