"""The lock: what `lyra check` last saw, how a change to it is told apart from tuning, and how it reaches the disk."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from lyra.engine import Engine
from lyra.errors import LyraError
from lyra.lock import Sample, StageLock, definition, differences, read_lock, target_commit, write_entry
from lyra.manifest import Stage
from lyra.models import Mapping, Param, StageDescription
from tests.unit.test_scan import git, git_repo, plant_git

LOCKED_BY_0_3 = Path(__file__).resolve().parents[1] / "fixtures" / "lock_of_0_3_0"


def entry(**changes: Any) -> StageLock:
    seen: dict[str, Any] = {
        "checked_at": datetime(2026, 12, 25, 12, 0, tzinfo=UTC),
        "target_commit": "7af69fa",
        "definition": "abc",
        "args": {"k": 5},
        "params": [Param(name="k", type="int", required=False, default=5)],
        "accepts_extra": False,
        "doc": "Searches the index.",
        "mapping": Mapping(documents="0"),
        "sample": Sample(seconds=21.0, documents=3),
    }
    return StageLock(**{**seen, **changes})


def test_the_file_has_the_documented_form(tmp_path: Path) -> None:
    path = tmp_path / "locks" / "toy.json"
    write_entry(path, "retrieve", entry())
    unset = dict.fromkeys(("id", "content", "score", "metadata", "answer", "scores"))
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "schema": 1,
        "stages": {
            "retrieve": {
                "checked_at": "2026-12-25T12:00:00Z",
                "target_commit": "7af69fa",
                "definition": "abc",
                "args": {"k": 5},
                "params": [{"name": "k", "type": "int", "required": False, "default": 5, "bound_to": None}],
                "accepts_extra": False,
                "doc": "Searches the index.",
                "mapping": {"documents": "0", **unset},
                "sample": {"seconds": 21.0, "documents": 3},
            }
        },
    }


def test_a_lock_of_lyra_0_2_has_no_docstrings(tmp_path: Path) -> None:
    path = tmp_path / "toy.json"
    write_entry(path, "retrieve", entry())
    old = json.loads(path.read_text(encoding="utf-8"))
    del old["stages"]["retrieve"]["doc"]
    path.write_text(json.dumps(old), encoding="utf-8")
    assert read_lock(path) == {"retrieve": entry(doc=None)}


def test_a_check_by_lyra_0_3_still_counts(tmp_path: Path) -> None:
    """The fixture's lock was written by 0.3.0 itself."""
    for folder, name in (("projects", "toy.toml"), ("projects", "toy_hooks.py"), ("locks", "toy.json")):
        (tmp_path / folder).mkdir(exist_ok=True)
        (tmp_path / folder / name).write_bytes((LOCKED_BY_0_3 / name).read_bytes())
    manifest = tmp_path / "projects" / "toy.toml"
    text = manifest.read_text(encoding="utf-8")
    text = text.replace("{root}", tmp_path.as_posix()).replace("{python}", Path(sys.executable).as_posix())
    manifest.write_text(text, encoding="utf-8")

    (toy,) = Engine(tmp_path).projects()
    assert toy.locks == dict.fromkeys(("retrieve", "rerank", "generate", "evaluate"), "checked")
    changed = text.replace('kind = "generate"', 'kind = "generate"\noutput = { given = "context" }')
    manifest.write_text(changed, encoding="utf-8")
    (toy,) = Engine(tmp_path).projects()
    assert [name for name, status in toy.locks.items() if status == "stale"] == ["generate"]


def test_an_entry_is_replaced_and_its_neighbours_stay(tmp_path: Path) -> None:
    path = tmp_path / "toy.json"
    write_entry(path, "retrieve", entry())
    write_entry(path, "rerank", entry(definition="def"))
    write_entry(path, "retrieve", entry(definition="new"))
    assert {name: seen.definition for name, seen in read_lock(path).items()} == {"retrieve": "new", "rerank": "def"}
    assert [file.name for file in tmp_path.iterdir()] == ["toy.json"]
    assert read_lock(tmp_path / "none.json") == {}


@pytest.mark.parametrize("text", ["", "{", "[]", '{"schema": 2, "stages": {}}', '{"schema": 1, "stages": {"a": {}}}'])
def test_a_file_that_makes_no_sense_is_refused_and_can_be_replaced(tmp_path: Path, text: str) -> None:
    path = tmp_path / "toy.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as caught:
        read_lock(path)
    assert "\n" not in str(caught.value) and "pydantic" not in str(caught.value)  # it is shown to people
    write_entry(path, "retrieve", entry())
    assert list(read_lock(path)) == ["retrieve"]


def test_writing_waits_for_a_reader_that_has_the_file_open(tmp_path: Path) -> None:
    """Only Windows refuses the rename; elsewhere this passes at once."""
    path = tmp_path / "toy.json"
    write_entry(path, "retrieve", entry())
    with path.open("rb") as held:
        threading.Timer(0.3, held.close).start()
        write_entry(path, "retrieve", entry(definition="new"))
    assert read_lock(path)["retrieve"].definition == "new"


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to replace an open file")
def test_a_file_held_too_long_is_a_readable_error_and_keeps_the_old_lock(tmp_path: Path) -> None:
    path = tmp_path / "toy.json"
    write_entry(path, "retrieve", entry())
    with path.open("rb"), pytest.raises(LyraError, match=r"toy\.json can't be written"):
        write_entry(path, "retrieve", entry(definition="new"))
    assert read_lock(path)["retrieve"].definition == "abc"
    assert [file.name for file in tmp_path.iterdir()] == ["toy.json"]


def stage(**changes: Any) -> Stage:
    given = {"name": "retrieve", "kind": "retrieve", "call": "a:f", "input": {"query": "q"}, "args": {"k": 5}}
    return Stage.model_validate({**given, **changes})


@pytest.mark.parametrize(
    "changes",
    [
        {"call": "a:g"},
        {"call": None, "url": "http://127.0.0.1/q"},
        {"input": {"query": "text"}},
        {"output": {"documents": "0"}},
        {"kind": "rerank", "input": {"query": "q", "documents": "d"}},
    ],
)
def test_what_changes_the_definition(changes: dict[str, Any]) -> None:
    assert definition(stage(**changes), b"") != definition(stage(), b"")


def test_tuning_a_stage_leaves_its_definition_alone() -> None:
    tuned = stage(args={"k": 9}, timeout_s=1, cold_timeout_s=2)
    assert definition(tuned, b"") == definition(stage(), b"")
    here = {"call": None, "url": "http://127.0.0.1/q"}
    assert definition(stage(**here, headers={"A": "b"}), b"") == definition(stage(**here), b"")


def test_the_hooks_file_counts_only_for_a_stage_that_calls_it() -> None:
    assert definition(stage(call="hooks:f"), b"1") != definition(stage(call="hooks:f"), b"2")
    assert definition(stage(), b"1") == definition(stage(), b"2")


def test_differences_are_named_one_by_one() -> None:
    locked = entry(
        params=[
            Param(name="q", required=True, bound_to="query"),
            Param(name="k", type="int", required=False, default=5),
            Param(name="mode", required=False),
            Param(name="formatted", required=False, default=False),
        ]
    )
    live = [
        Param(name="q", required=True, bound_to="query"),
        Param(name="k", type="float", required=False, default=10),
        Param(name="mode", required=True),
        Param(name="rerank", required=False),
    ]
    text = differences(locked, StageDescription(params=live, accepts_extra=True))
    assert len(text) == 5
    for words, line in zip(
        [("`formatted`", "gone"), ("`k`", "5", "10", "int", "float"), ("`mode`", "required"), ("`rerank`", "new"), ()],
        text,
        strict=True,
    ):
        assert all(word in line for word in words), line
    assert differences(locked, StageDescription(params=locked.params, doc="Other words.")) == []


def test_the_commit_of_the_target(tmp_path: Path) -> None:
    assert target_commit(None) is None
    assert target_commit(tmp_path) is None
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    assert target_commit(tmp_path) is None  # a repo without a commit
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout
    commit = target_commit(tmp_path)
    assert commit and len(commit) >= 7 and head.startswith(commit)


def test_a_git_in_the_current_folder_or_in_the_target_is_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = git_repo(tmp_path)
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-qm", "x")
    commit = target_commit(root)
    elsewhere = tmp_path / "elsewhere"
    for folder in (root, elsewhere):
        plant_git(folder)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)  # when set, it hides the problem
    path = os.environ["PATH"]

    for folder in (root, elsewhere):
        monkeypatch.chdir(folder)
        for entry in ("", str(root)):
            monkeypatch.setenv("PATH", entry + os.pathsep + path)
            assert commit and target_commit(root) == commit
    assert not list(tmp_path.rglob("git.ran"))

    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert target_commit(root) is None
