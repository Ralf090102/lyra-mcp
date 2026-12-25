"""The installed `lyra` command, run as a process against real workers."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from lyra.manifest import load_manifest
from lyra.scan import PLACEHOLDER_QUERY
from tests.toy import TOY_ROOT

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
