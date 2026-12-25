"""Drafting a manifest from source. The repos are read as text; none of their code runs."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest


from lyra.errors import InputError
from lyra.manifest import Manifest, load_manifest
from lyra.models import StageKind
from lyra.scan import PLACEHOLDER_QUERY, Draft, draft
from tests.toy import TOY_ROOT, make_home


SCAN_REPOS = Path(__file__).resolve().parents[1] / "fixtures" / "scan_repos"


def load(found: Draft, tmp_path: Path) -> Manifest:
    """The draft as `lyra init` would write it, read back by the real loader."""
    name = found.manifest.split('name = "', 1)[1].split('"', 1)[0]
    folder = tmp_path / "drafted"
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}.toml"
    path.write_text(found.manifest, encoding="utf-8")
    return load_manifest(path)


def test_the_toy_draft_loads_and_matches_the_hand_written_manifest(tmp_path: Path) -> None:
    found = draft(TOY_ROOT, python=sys.executable)

    drafted = load(found, tmp_path)
    by_hand = load_manifest(make_home(tmp_path) / "projects" / "toy.toml")
    for stage in ("retrieve", "rerank"):
        assert drafted.stages[stage].call == by_hand.stages[stage].call
        assert drafted.stages[stage].input == by_hand.stages[stage].input
    assert drafted.pipelines["query"].steps == ["retrieve", "rerank"]


def repo(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "target"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def ranked(root: Path, kind: StageKind) -> list[str]:
    return [candidate.call for candidate in draft(root, python=sys.executable).candidates[kind]]


def test_an_exact_name_ranks_above_a_prefix(tmp_path: Path) -> None:
    root = repo(
        tmp_path,
        {"a.py": "def similarity_search_with_score(query): ...\n", "b.py": "def search(query): ...\n"},
    )

    assert ranked(root, "retrieve") == ["b:search", "a:similarity_search_with_score"]


def test_a_class_named_for_the_kind_ranks_up(tmp_path: Path) -> None:
    root = repo(
        tmp_path,
        {
            "a.py": "class Store:\n    def search(self, query): ...\n",
            "b.py": "class DocRetriever:\n    def search(self, query): ...\n",
        },
    )

    assert ranked(root, "retrieve") == ["b:DocRetriever().search", "a:Store().search"]


def test_a_path_named_for_the_kind_ranks_up(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": "def search(query): ...\n", "retrieval/b.py": "def search(query): ...\n"})

    assert ranked(root, "retrieve") == ["retrieval.b:search", "a:search"]


def test_a_query_taken_first_ranks_up(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": "def search(index, query): ...\n", "b.py": "def search(query, index): ...\n"})

    assert ranked(root, "retrieve") == ["b:search", "a:search"]


def test_a_class_built_without_arguments_ranks_up(tmp_path: Path) -> None:
    root = repo(
        tmp_path,
        {
            "a.py": "class A:\n    def __init__(self, config): ...\n    def search(self, query): ...\n",
            "b.py": "class B:\n    def __init__(self, config=None): ...\n    def search(self, query): ...\n",
        },
    )

    assert ranked(root, "retrieve") == ["b:B().search", "a:A().search"]


def test_a_reranker_that_takes_dicts_ranks_above_one_that_takes_the_targets_class(tmp_path: Path) -> None:
    text = """
def rerank(query: str, documents: list[Document]): ...
def rerank_search_results(query: str, search_results: list[dict[str, Any]]): ...
"""
    root = repo(tmp_path, {"a.py": text})

    assert ranked(root, "rerank") == ["a:rerank_search_results", "a:rerank"]


def test_the_two_reranker_shape_picks_the_classs_dict_version(tmp_path: Path) -> None:
    found = draft(SCAN_REPOS / "two_rerankers", python=sys.executable)

    stages = load(found, tmp_path).stages
    assert list(stages) == ["rerank"]  # `evaluate(self)` takes no answer, so there is no evaluator
    assert stages["rerank"].call == "src.retrieval.reranker:RerankerManager().rerank_search_results"
    assert stages["rerank"].input == {"query": "query", "documents": "search_results"}
    assert any("[3] ragas/judge.py" in note for note in found.notes)


def test_target_code_is_never_run(tmp_path: Path) -> None:
    root = tmp_path / "target"
    shutil.copytree(SCAN_REPOS / "raises_on_import", root)

    found = draft(root, python=sys.executable)

    assert load(found, tmp_path).stages["retrieve"].call == "pkg.search:Retriever().retrieve"
    assert not list(root.rglob("imported.marker"))


@pytest.mark.parametrize(
    ("kind", "source"),
    [
        ("retrieve", "def retrieve(topic): ..."),
        ("generate", "def generate(prompt): ..."),
        ("rerank", "def rerank(query): ..."),
        ("rerank", "def rerank(documents): ..."),
        ("evaluate", "def evaluate(query, reference): ..."),
    ],
)
def test_a_function_without_a_place_for_a_required_input_is_no_candidate(
    tmp_path: Path, kind: StageKind, source: str
) -> None:
    assert ranked(repo(tmp_path, {"a.py": source}), kind) == []


def test_every_runner_up_is_a_comment_with_file_and_line(tmp_path: Path) -> None:
    root = repo(tmp_path, {f"{name}.py": "\ndef search(query): ...\n" for name in "abcdef"})

    found = draft(root, python=sys.executable)

    assert load(found, tmp_path).stages["retrieve"].call == "a:search"
    for name in "bcd":
        assert f"# also possible: {name}:search ({name}.py:2)" in found.manifest
    for name in "ef":  # ranked too low to say more about
        assert f"# further down: {name}:search ({name}.py:2)" in found.manifest


def test_what_is_defined_under_a_condition_is_listed_once(tmp_path: Path) -> None:
    """As around an import that may be missing. Whether it is there only `lyra check` can tell."""
    source = """
try:
    import torch
except ImportError:
    torch = None

if torch:
    class Reranker:
        def rerank(self, query, documents): ...
else:
    class Reranker:
        def rerank(self, query, documents): ...

try:
    pass
except Exception:
    def retrieve(query): ...

class Generator:
    if torch:
        def generate(self, query): ...
"""
    found = draft(repo(tmp_path, {"r.py": source}), python=sys.executable)

    calls = {kind: stage.call for kind, stage in load(found, tmp_path).stages.items()}
    assert calls == {
        "retrieve": "r:retrieve",
        "rerank": "r:Reranker().rerank",
        "generate": "r:Generator().generate",
    }
    assert "also possible" not in found.manifest


@pytest.mark.parametrize(
    "source",
    [
        "def retrieve(query): ...\nif fast:\n    def retrieve(*args, **kwargs): ...\n",
        "try:\n    def retrieve(query): ...\nexcept ImportError:\n    def retrieve(*args, **kwargs): ...\n",
        "@overload\ndef retrieve(query: str): ...\ndef retrieve(*args, **kwargs): ...\n",
        "try:\n    class R:\n        def retrieve(self, query): ...\nexcept ImportError:\n"
        "    class R:\n        def retrieve(self, *args, **kwargs): ...\n",
    ],
    ids=["if", "try", "overload", "class"],
)
def test_a_stand_in_does_not_hide_the_real_definition(tmp_path: Path, source: str) -> None:
    found = draft(repo(tmp_path, {"r.py": source}), python=sys.executable)

    [candidate] = found.candidates["retrieve"]
    assert candidate.call in ("r:retrieve", "r:R().retrieve") and candidate.call in found.manifest


def test_what_an_import_does_not_define_is_no_candidate(tmp_path: Path) -> None:
    source = """
if TYPE_CHECKING:
    def retrieve(query): ...
if __name__ == "__main__":
    def retrieve(query): ...
else:
    def invoke(query): ...
if "__main__" == __name__:
    def retrieve(query): ...
if faiss.__name__ == "faiss":
    def similarity_search(query): ...
def search(query): ...
"""
    found = draft(repo(tmp_path, {"r.py": source}), python=sys.executable)

    assert {candidate.call for candidate in found.candidates["retrieve"]} == {
        "r:invoke",
        "r:search",
        "r:similarity_search",
    }


def test_the_list_of_runners_up_says_how_many_it_leaves_out(tmp_path: Path) -> None:
    source = "\n".join(f"def similarity_search_{number}(query): ..." for number in range(60))

    found = draft(repo(tmp_path, {"a.py": source}), python=sys.executable)

    comments = [line for line in found.manifest.splitlines() if line.startswith("#") and "a:similarity_search" in line]
    assert len(comments) == 50
    assert "# and 9 more" in found.manifest


def test_args_are_empty_and_what_could_go_there_is_listed(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": "def search(query, k: int = 5, mode='hy\\nbrid', *, collection): ...\n"})

    found = draft(root, python=sys.executable)

    assert load(found, tmp_path).stages["retrieve"].args == {}
    assert "# can go in args: k = 5, mode = 'hy\\nbrid', collection (required)\n" in found.manifest


def test_parameters_that_can_change_the_result_shape_are_pointed_out(tmp_path: Path) -> None:
    text = "def search(query, formatted=True, include_timing=False, return_scores=1, as_text=0, stream=False, k=5): ..."

    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    warning = next(line for line in found.manifest.splitlines() if line.startswith("# check"))
    for name in ("formatted = True", "include_timing", "return_scores", "as_text", "stream"):
        assert name in warning
    assert " k = " not in warning
    assert any("formatted" in note for note in found.notes)


def test_a_best_candidate_that_needs_constructor_arguments_is_commented_out(tmp_path: Path) -> None:
    text = """
class Generator:
    def __init__(self, config, client, style="plain"): ...
    def generate(self, question, documents=None): ...

class Retriever:
    def retrieve(self, query): ...
"""
    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    assert list(load(found, tmp_path).stages) == ["retrieve"]
    assert '# call = "a:Generator().generate"' in found.manifest
    said = "Generator() seems to need config, client"
    assert said in found.manifest and "hook" in found.manifest
    assert any(said in note and "hook" in note for note in found.notes)


def test_a_dataclass_field_without_a_default_is_a_constructor_argument(tmp_path: Path) -> None:
    text = """
@dataclass
class Retriever:
    index: str
    k: int = 5
    def retrieve(self, query): ...
"""
    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    assert found.candidates["retrieve"][0].needs == ("index",)


def test_a_repo_without_candidates_gets_a_template_and_a_note(tmp_path: Path) -> None:
    found = draft(repo(tmp_path, {"a.py": "def main(): ...\n"}), python=sys.executable)

    assert "# [stages.retrieve]" in found.manifest
    assert any("no stage" in note for note in found.notes)
    assert all(not ranked_ for ranked_ in found.candidates.values())
    # Uncommenting the template gives a manifest that loads.
    head, _, template = found.manifest.partition("A template:")
    filled = head + "\n" + "\n".join(line.removeprefix("# ") for line in template.splitlines()[1:])
    assert load(Draft(filled, [], {}), tmp_path).stages["retrieve"].kind == "retrieve"


def test_without_a_python_the_notes_say_to_pass_one(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": "def search(query): ..."})

    assert any("--python" in note for note in draft(root).notes)
    assert any("--python" in note for note in draft(root, python=tmp_path / "nowhere").notes)


def test_the_venv_in_the_root_is_enough(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": "def search(query): ..."})
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    python.touch()

    found = draft(root)

    assert load(found, tmp_path).python == python
    assert not any("--python" in note for note in found.notes)


def test_a_method_only_a_base_class_has_is_noted_and_not_drafted(tmp_path: Path) -> None:
    text = """
class Base:
    def retrieve(self, query): ...

class Child(Base):
    pass

class VectorRetriever(BaseRetriever):
    def _get_relevant_documents(self, query): ...
"""
    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    assert [candidate.call for candidate in found.candidates["retrieve"]] == ["a:Base().retrieve"]
    assert any("Child" in note and "retrieve" in note and "Base" in note for note in found.notes)
    assert any("VectorRetriever" in note and "BaseRetriever" in note for note in found.notes)


def test_static_and_class_methods_are_called_on_the_class(tmp_path: Path) -> None:
    text = """
class Search:
    def __init__(self, config): ...
    @staticmethod
    def search(query): ...
    @classmethod
    def retrieve(cls, query): ...
"""
    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    assert [(c.call, c.needs) for c in found.candidates["retrieve"]] == [
        ("a:Search.search", ()),
        ("a:Search.retrieve", ()),
    ]


def test_methods_that_cannot_be_called_are_no_candidates(tmp_path: Path) -> None:
    text = """
class Base(ABC):
    @abstractmethod
    def retrieve(self, query): ...
    def _search(self, query): ...

class Shape(Protocol):
    def search(self, query): ...

class _Hidden:
    def search(self, query): ...
"""
    assert ranked(repo(tmp_path, {"a.py": text}), "retrieve") == []


def test_two_classes_of_one_name_are_both_kept(tmp_path: Path) -> None:
    text = "class Retriever:\n    def retrieve(self, query): ..."
    root = repo(tmp_path, {"old/a.py": text, "new/a.py": text})

    assert ranked(root, "retrieve") == ["new.a:Retriever().retrieve", "old.a:Retriever().retrieve"]


def test_odd_files_are_read_or_counted(tmp_path: Path) -> None:
    root = repo(
        tmp_path,
        {
            "package/search.py": "def search(query): ...",  # no __init__.py
            "broken.py": "def search(query:\n",
            "large.py": "def search(query): ...\n" + "#" * 1_000_000,
            "my-tools/search.py": "def search(query): ...",
            "hooks.py": "def search(query): ...",
        },
    )
    (root / "bom.py").write_bytes(b"\xef\xbb\xbfdef search(query): ...\n")

    found = draft(root, python=sys.executable)

    assert [candidate.call for candidate in found.candidates["retrieve"]] == ["bom:search", "package.search:search"]
    said = "\n".join(found.notes)
    for name in ("broken.py", "large.py", "my-tools/search.py", "hooks.py"):
        assert name in said


def test_tests_environments_and_build_output_are_not_read(tmp_path: Path) -> None:
    folders = ("tests", "test", "docs", "examples", "migrations", ".hidden", "venv", "node_modules")
    folders += ("site-packages", "build", "dist", "odd_env")
    files = {f"{folder}/a.py": "def search(query): ..." for folder in folders}
    root = repo(tmp_path, {**files, "odd_env/pyvenv.cfg": "", "app/a.py": "def search(query): ..."})

    assert ranked(root, "retrieve") == ["app.a:search"]


def test_in_a_git_repo_only_tracked_files_are_read(tmp_path: Path) -> None:
    source = "def search(query): ..."
    root = repo(tmp_path, {"tracked.py": source, "tests/a.py": source, "scratch.py": source})
    for command in (["init", "-q"], ["add", "tracked.py", "tests/a.py"]):
        subprocess.run(["git", "-C", str(root), *command], check=True)

    assert ranked(root, "retrieve") == ["tracked:search"]


@pytest.mark.parametrize(("folder", "name"), [("My RAG.v2", "my-rag-v2"), ("___", "project")])
def test_the_name_comes_from_the_folder(tmp_path: Path, folder: str, name: str) -> None:
    root = tmp_path / folder
    root.mkdir()

    assert f'name = "{name}"\n' in draft(root).manifest


def test_a_name_or_a_root_that_cannot_work_is_refused(tmp_path: Path) -> None:
    with pytest.raises(InputError, match="project name"):
        draft(tmp_path, name="My RAG")
    with pytest.raises(InputError, match="no such folder"):
        draft(tmp_path / "gone")


def test_the_check_query_is_a_placeholder(tmp_path: Path) -> None:
    found = draft(TOY_ROOT, python=sys.executable)

    assert load(found, tmp_path).check.query == PLACEHOLDER_QUERY


def test_a_repo_git_cannot_list_is_walked_and_the_notes_say_so(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": "def search(query): ...", ".git": "not a gitfile"})

    found = draft(root, python=sys.executable)

    assert [candidate.call for candidate in found.candidates["retrieve"]] == ["a:search"]
    assert any("git" in note for note in found.notes)


# --- the repo can't get anything run ------------------------------------------------------------------------


def git(root: Path, *command: str) -> None:
    subprocess.run(["git", "-C", str(root), *command], check=True, capture_output=True)


def git_repo(tmp_path: Path) -> Path:
    """One tracked and one untracked file: only a real git listing leaves the second out."""
    root = repo(tmp_path, {"a.py": "def search(query): ...", "untracked.py": "def search(query): ..."})
    git(root, "init", "-q")
    git(root, "add", "a.py")
    return root


def plant_git(folder: Path) -> None:
    """A `git` of the repo's own. On Windows a harmless program that fails on git's arguments."""
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe", folder / "git.exe")
    else:
        program = folder / "git"
        program.write_text(f'#!/bin/sh\ntouch "{folder}/git.ran"\nexit 1\n', encoding="utf-8")
        program.chmod(0o755)


@pytest.mark.parametrize("entry", ["", ".", "bin", "{root}", "{root}/bin", "{cwd}"])
def test_a_git_planted_in_the_repo_is_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str) -> None:
    root = git_repo(tmp_path)
    cwd = tmp_path / "elsewhere" if entry == "{cwd}" else root
    for folder in (root, root / "bin", cwd):
        plant_git(folder)
    monkeypatch.chdir(cwd)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)  # when set, it hides the problem
    monkeypatch.setenv("PATH", entry.format(root=root, cwd=cwd) + os.pathsep + os.environ["PATH"])

    found = draft(root, python=sys.executable)

    assert [candidate.call for candidate in found.candidates["retrieve"]] == ["a:search"]
    assert not list(tmp_path.rglob("git.ran"))


def test_without_a_git_on_the_path_the_folder_is_walked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = git_repo(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    found = draft(root, python=sys.executable)

    assert len(found.candidates["retrieve"]) == 2
    assert any("no git on PATH" in note for note in found.notes)


def test_the_repos_own_fsmonitor_program_is_not_run(tmp_path: Path) -> None:
    root = git_repo(tmp_path)
    git(root, "config", "core.fsmonitor", "echo ran > fsmonitor.marker; false")

    draft(root, python=sys.executable)

    assert not (root / "fsmonitor.marker").exists()


# --- one bad file or folder never stops the draft -----------------------------------------------------------

GOOD = "def search(query): ..."


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 0)() == 0, reason="needs permissions that bind the user")
def test_a_folder_that_cannot_be_read_is_skipped_and_counted(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": GOOD, "data/b.py": GOOD, ".venv/pyvenv.cfg": ""})
    for folder in ("data", ".venv"):
        (root / folder).chmod(0)
    try:
        found = draft(root, python=sys.executable)
        draft(root)  # looking for the target's own interpreter mustn't fail either
    finally:
        for folder in ("data", ".venv"):
            (root / folder).chmod(0o755)

    assert [candidate.call for candidate in found.candidates["retrieve"]] == ["a:search"]
    assert any("1 folder(s)" in note and "data" in note for note in found.notes)


@pytest.mark.parametrize(
    "source",
    ["def search(query, n=" + "+".join(["1"] * 500) + "): ...", "x = " + "-" * 100_000 + "1"],
    ids=["deep default", "deep expression"],
)
def test_a_file_too_deep_to_read_is_skipped_and_counted(tmp_path: Path, source: str) -> None:
    root = repo(tmp_path, {"deep.py": source, "good.py": GOOD})

    found = draft(root, python=sys.executable)

    assert [candidate.call for candidate in found.candidates["retrieve"]] == ["good:search"]
    assert any("deep.py" in note for note in found.notes)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes among files here")
@pytest.mark.timeout(10)
def test_a_named_pipe_is_not_opened(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": GOOD})
    os.mkfifo(root / "z.py")

    found = draft(root, python=sys.executable)

    assert [candidate.call for candidate in found.candidates["retrieve"]] == ["a:search"]
    assert any("z.py" in note and "regular" in note for note in found.notes)


@pytest.mark.skipif(os.name == "nt", reason="symlinks to devices are a POSIX matter")
def test_a_tracked_link_to_a_device_is_not_opened(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": GOOD})
    (root / "z.py").symlink_to(os.devnull)  # stands for any device; a regression with /dev/zero would never end
    git(root, "init", "-q")
    git(root, "add", "a.py", "z.py")

    found = draft(root, python=sys.executable)

    assert any("z.py" in note and "regular" in note for note in found.notes)


# --- constructors -------------------------------------------------------------------------------------------

USES_BASE = "class Retriever(Base):\n    def retrieve(self, query): ..."
NEEDS_CONFIG = "class Base:\n    def __init__(self, config): ...\n"


@pytest.mark.parametrize(
    ("files", "needs"),
    [
        ({"a.py": NEEDS_CONFIG + USES_BASE}, ("config",)),
        ({"a.py": "from z import Base\n" + USES_BASE, "z.py": NEEDS_CONFIG}, ("config",)),
        # The base in the same file is the one meant.
        ({"a.py": NEEDS_CONFIG, "m.py": "class Base:\n    pass\n" + USES_BASE}, ()),
        (
            {"a.py": NEEDS_CONFIG + "class Middle(Base):\n    pass\n" + USES_BASE.replace("(Base)", "(Middle)")},
            ("config",),
        ),
        (
            {"a.py": NEEDS_CONFIG.replace("Base:", "Base(Generic[T]):") + USES_BASE.replace("(Base)", "(Base[int])")},
            ("config",),
        ),
        (
            {
                "a.py": "@dataclass\nclass Base:\n    index: str\n    size: int\n@dataclass\nclass Retriever(Base):\n    size: int = 1\n    def retrieve(self, query): ..."
            },
            ("index",),
        ),
        ({"a.py": "@dataclass\nclass Base:\n    index: str\n" + USES_BASE}, ("index",)),
    ],
    ids=["same file", "other file", "same file first", "two levels", "generic", "dataclass", "child of a dataclass"],
)
def test_a_constructor_inherited_from_a_scanned_class_counts(
    tmp_path: Path, files: dict[str, str], needs: tuple[str, ...]
) -> None:
    found = draft(repo(tmp_path, files), python=sys.executable)

    assert found.candidates["retrieve"][0].needs == needs


def test_a_pydantic_field_without_a_default_is_a_constructor_argument(tmp_path: Path) -> None:
    text = """
from pydantic import BaseModel, Field

class Settings(BaseModel):
    index: str
    tag: str = Field(...)
    note: str = Field(description="x")

class Retriever(Settings):
    k: int = 5
    size: int = Field(5)
    many: list = Field(default_factory=list)
    _cache: dict
    def retrieve(self, query): ...
"""
    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    assert found.candidates["retrieve"][0].needs == ("index", "tag", "note")


def test_a_constructor_a_library_holds_is_said_to_be_unread(tmp_path: Path) -> None:
    text = "from somewhere import LibraryStore\nclass Retriever(LibraryStore):\n    def retrieve(self, query): ..."

    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    assert list(load(found, tmp_path).stages) == ["retrieve"]
    line = next(line for line in found.manifest.splitlines() if "couldn't be read" in line)
    assert line.startswith("#") and "LibraryStore" in line
    assert any("LibraryStore" in note and "couldn't be read" in note for note in found.notes)


@pytest.mark.parametrize(
    "header",
    ["class Retriever:", "class Retriever(object):", "class Retriever(ABC):", "class Retriever(Generic[T]):"],
)
def test_bases_that_take_nothing_are_not_called_unread(tmp_path: Path, header: str) -> None:
    found = draft(repo(tmp_path, {"a.py": header + "\n    def retrieve(self, query): ..."}), python=sys.executable)

    assert "couldn't be read" not in found.manifest


def test_a_class_variable_is_no_constructor_argument(tmp_path: Path) -> None:
    text = """
@dataclass
class Retriever:
    one: ClassVar[int]
    two: typing.ClassVar
    three: "ClassVar[str]"
    def retrieve(self, query): ...
"""
    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    assert found.candidates["retrieve"][0].needs == ()


def test_a_subscripted_protocol_is_no_candidate(tmp_path: Path) -> None:
    text = "class Retriever(Protocol[T]):\n    def retrieve(self, query): ..."

    assert ranked(repo(tmp_path, {"a.py": text}), "retrieve") == []


# --- what is said, and what is written ----------------------------------------------------------------------


def test_skipped_folders_are_skipped_in_any_case(tmp_path: Path) -> None:
    root = repo(tmp_path, {"Tests/a.py": GOOD, "DOCS/a.py": GOOD, "app/a.py": GOOD})

    assert ranked(root, "retrieve") == ["app.a:search"]


def test_skipped_folders_are_skipped_below_the_top_level(tmp_path: Path) -> None:
    root = repo(tmp_path, {"app/tests/a.py": GOOD, "app/sub/docs/a.py": GOOD, "app/a.py": GOOD})

    assert ranked(root, "retrieve") == ["app.a:search"]


def test_a_git_repo_that_tracks_nothing_yet_says_so(tmp_path: Path) -> None:
    root = repo(tmp_path, {"a.py": GOOD})
    git(root, "init", "-q")

    assert any("git tracks no Python files" in note for note in draft(root, python=sys.executable).notes)


@pytest.mark.parametrize(
    ("kind", "source"),
    [
        ("retrieve", "def search(query, /): ..."),
        ("rerank", "def rerank(query, documents, /): ..."),
        ("generate", "def generate(question, /, style='x'): ..."),
    ],
)
def test_a_function_dropped_for_a_positional_only_input_is_named(tmp_path: Path, kind: StageKind, source: str) -> None:
    found = draft(repo(tmp_path, {"a.py": source}), python=sys.executable)

    assert found.candidates[kind] == []
    name = source.split("(")[0].removeprefix("def ")
    assert any(f"a:{name}" in note and "hook" in note for note in found.notes)


def test_the_notes_say_when_the_manifest_will_not_load_yet(tmp_path: Path) -> None:
    text = "class Retriever:\n    def __init__(self, config): ...\n    def retrieve(self, query): ..."

    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    assert any("won't load" in note for note in found.notes)


def test_a_generators_documents_are_mapped(tmp_path: Path) -> None:
    found = draft(repo(tmp_path, {"a.py": "def generate(question, passages=None): ..."}), python=sys.executable)

    assert load(found, tmp_path).stages["generate"].input == {"query": "question", "documents": "passages"}


@pytest.mark.parametrize(
    ("kind", "prefixed", "exact", "params"),
    [
        ("rerank", "rerank_all", "rerank", "query, documents"),
        ("generate", "generate_text", "generate", "query"),
        ("evaluate", "evaluate_all", "evaluate", "answer"),
        ("evaluate", "score_all", "score", "answer"),
    ],
)
def test_exact_names_rank_above_prefixes_for_every_kind(
    tmp_path: Path, kind: StageKind, prefixed: str, exact: str, params: str
) -> None:
    root = repo(tmp_path, {"a.py": f"def {prefixed}({params}): ...", "b.py": f"def {exact}({params}): ..."})

    assert ranked(root, kind) == [f"b:{exact}", f"a:{prefixed}"]


def test_text_from_the_repo_cannot_break_the_toml(tmp_path: Path) -> None:
    # A format spec is the one place `ast.unparse` leaves a control character as it is.
    root = tmp_path / ("o'dd" if os.name == "nt" else 'a "b" \\ c\nd')
    root.mkdir()
    source = "def search(query, sep='\"\\'\\\\\\n', pad=f'{x:\\x1b}', end=f'{x:\\r}'): ..."
    (root / "a.py").write_text(source, encoding="utf-8")

    found = draft(root, python=sys.executable)

    assert load(found, tmp_path).root == root


# --- when the source can't settle a constructor, nothing is guessed -----------------------------------------

RETRIEVES = "    def retrieve(self, query): ...\n"


def needing(name: str) -> str:
    return f"class Base:\n    def __init__(self, {name}): ...\n"


TWO_BASES = {"pkg/__init__.py": "", "pkg/one.py": needing("one"), "pkg/two.py": needing("two")}


@pytest.mark.parametrize(
    ("header", "needs"),
    [
        ("from pkg.one import Base\nclass Retriever(Base):\n", "one"),
        ("from pkg.two import Base\nclass Retriever(Base):\n", "two"),
        ("from .two import Base\nclass Retriever(Base):\n", "two"),
        ("from pkg.two import Base as Store\nclass Retriever(Store):\n", "two"),
        ("from pkg import two\nclass Retriever(two.Base):\n", "two"),
        ("import pkg.two\nclass Retriever(pkg.two.Base):\n", "two"),
        ("import pkg.two as stores\nclass Retriever(stores.Base):\n", "two"),
    ],
    ids=["first", "second", "relative", "renamed", "module", "dotted", "module renamed"],
)
def test_the_import_says_which_of_two_bases_is_meant(tmp_path: Path, header: str, needs: str) -> None:
    root = repo(tmp_path, {**TWO_BASES, "pkg/retriever.py": header + RETRIEVES})

    found = draft(root, python=sys.executable)

    assert found.candidates["retrieve"][0].needs == (needs,)


def test_a_base_a_package_passes_on_is_followed(tmp_path: Path) -> None:
    files = {**TWO_BASES, "pkg/__init__.py": "from .two import Base\n"}
    files["r.py"] = "from pkg import Base\nclass Retriever(Base):\n" + RETRIEVES

    found = draft(repo(tmp_path, files), python=sys.executable)

    assert found.candidates["retrieve"][0].needs == ("two",)


def assert_unsure(tmp_path: Path, files: dict[str, str], said: str) -> None:
    """The stage stays active, and a comment and a note say what couldn't be read."""
    found = draft(repo(tmp_path, files), python=sys.executable)

    best = found.candidates["retrieve"][0]
    assert (best.class_name, best.needs) == ("Retriever", ())
    assert "retrieve" in load(found, tmp_path).stages
    comment = next((line for line in found.manifest.splitlines() if "couldn't be read" in line), "")
    assert comment.startswith("#") and said in comment
    assert any("couldn't be read" in note and said in note for note in found.notes)


SUB = "class Retriever(Base):\n" + RETRIEVES
PLAIN = "class Retriever:\n" + RETRIEVES


@pytest.mark.parametrize(
    ("source", "said"),
    [
        ("from pkg.one import *\n" + SUB, "Base"),
        ("try:\n    from pkg.one import Base\nexcept ImportError:\n    from pkg.two import Base\n" + SUB, "Base"),
        ("from lib.core import Base\n" + SUB, "lib.core.Base"),
        ("Base = make_base()\n" + SUB, "Base"),
        ("if FAST:\n    class Base:\n        pass\n" + SUB, "Base"),
        (needing("a") + "Base = wrap(Base)\n" + SUB, "Base"),
        ("@registry.add\n" + PLAIN, "add"),
        (PLAIN + "Retriever = wrap(Retriever)\n", "replaced"),
        (PLAIN + "Retriever.__init__ = other_init\n", "replaced"),
        (PLAIN + "setattr(Retriever, '__init__', other_init)\n", "replaced"),
        ("class Retriever(metaclass=Meta):\n" + RETRIEVES, "metaclass"),
        (PLAIN + "    def __new__(cls, config): ...\n", "__new__"),
        (PLAIN + "    __init__ = shared_init\n", "__init__"),
        (PLAIN + "    if FAST:\n        def __init__(self, a): ...\n", "__init__"),
        (PLAIN + "    @inject\n    def __init__(self, store): ...\n", "inject"),
        (PLAIN + "    @overload\n    def __init__(self, a: int): ...\n", "overload"),
        ("@dataclass(init=FLAG)\n" + PLAIN + "    index: str\n", "init"),
        (needing("a") + SUB + "    def __init__(self, *args, **kwargs):\n        super().__init__(*args)\n", "passes"),
    ],
    ids=[
        "star import",
        "two imports",
        "library",
        "made base",
        "conditional base",
        "replaced base",
        "decorator",
        "replaced",
        "patched",
        "setattr",
        "metaclass",
        "new",
        "assigned init",
        "conditional init",
        "decorated init",
        "stubs only",
        "unclear init flag",
        "forwarding",
    ],
)
def test_what_the_source_cannot_settle_is_not_guessed(tmp_path: Path, source: str, said: str) -> None:
    assert_unsure(tmp_path, {**TWO_BASES, "r.py": source}, said)


@pytest.mark.parametrize(
    "bases",
    [
        "class A:\n    def __init__(self, a): ...\nclass B:\n    def __init__(self, b): ...\nclass Retriever(A, B):\n",
        "class A:\n    pass\nclass B:\n    def __init__(self, b): ...\nclass Retriever(A, B):\n",
        "class Top:\n    def __init__(self, top): ...\nclass A(Top):\n    pass\n"
        "class B(Top):\n    def __init__(self, b): ...\nclass Retriever(A, B):\n",
    ],
    ids=["two parents", "the other order", "diamond"],
)
def test_more_than_one_base_is_not_guessed(tmp_path: Path, bases: str) -> None:
    assert_unsure(tmp_path, {"r.py": bases + RETRIEVES}, "more than one base")


def test_bases_that_go_in_a_circle_end(tmp_path: Path) -> None:
    files = {
        "a.py": "from r import Retriever\nclass Base(Retriever):\n    pass\n",
        "r.py": "from a import Base\n" + SUB,
    }

    assert_unsure(tmp_path, files, "circle")


@pytest.mark.parametrize(
    ("source", "needs"),
    [
        # The nearest constructor is the one that runs.
        (
            needing("root") + "class Middle(Base):\n    def __init__(self, middle): ...\nclass Retriever(Middle):\n",
            ("middle",),
        ),
        # A nearer field overrides a farther one, with a default or without.
        (
            "@dataclass\nclass Base:\n    a: int\n    b: int = 1\n@dataclass\nclass Retriever(Base):\n"
            "    b: int\n    a: int = 1\n",
            (),
        ),
        ("@dataclass(init=False)\nclass Retriever:\n    index: str\n", ()),
        (needing("config") + "@dataclass(init=False)\nclass Retriever(Base):\n    index: str\n", ("config",)),
        ("@dataclass(init=False)\nclass Retriever:\n    index: str\n    def __init__(self, path): ...\n", ("path",)),
        (
            "@dataclass(init=False)\nclass Base:\n    a: int\n@dataclass\nclass Retriever(Base):\n    b: int\n",
            ("a", "b"),
        ),
        (
            "class Retriever:\n    @overload\n    def __init__(self, a: int): ...\n"
            "    @typing.overload\n    def __init__(self, b: str): ...\n    def __init__(self, c=None): ...\n",
            (),
        ),
        (
            "from dataclasses import KW_ONLY, dataclass\n@dataclass\nclass Retriever:\n    _: KW_ONLY\n    k: int = 1\n",
            (),
        ),
        (
            "from pydantic import BaseModel, Field\nclass Retriever(BaseModel):\n"
            "    x: Annotated[int, Field(default=5)]\n    y: Annotated[list, Field(default_factory=list)]\n"
            "    z: Annotated[int, Field(5)]\n    w: Annotated[int, Field(gt=0)]\n",
            ("w",),
        ),
        ("import pydantic\nclass Retriever(pydantic.BaseModel):\n    index: str\n", ("index",)),
    ],
    ids=[
        "nearest init",
        "field override",
        "init=False",
        "init=False inherits",
        "init=False own",
        "init=False parent",
        "overload",
        "KW_ONLY",
        "Annotated",
        "pydantic.BaseModel",
    ],
)
def test_a_constructor_the_source_does_settle(tmp_path: Path, source: str, needs: tuple[str, ...]) -> None:
    found = draft(repo(tmp_path, {"r.py": source + RETRIEVES}), python=sys.executable)

    assert found.candidates["retrieve"][0].needs == needs
    assert "couldn't be read" not in found.manifest


@pytest.mark.parametrize("default", [r"f'{x:\ud800}'", r'"\ud800"', r"f'{x:\udcff}'"])
def test_a_lone_surrogate_in_a_default_still_gives_a_draft_that_can_be_written(tmp_path: Path, default: str) -> None:
    root = repo(tmp_path, {"a.py": f"def search(query, pad={default}): ..."})

    found = draft(root, python=sys.executable)

    found.manifest.encode("utf-8")
    assert load(found, tmp_path).stages["retrieve"].call == "a:search"


@pytest.mark.parametrize("python", [r"C:\Program Files\py\new\python.exe", 'quo"ted/python', "line\nbreak/python"])
def test_the_python_path_is_written_as_it_was_given(tmp_path: Path, python: str) -> None:
    found = draft(repo(tmp_path, {"a.py": GOOD}), python=python)

    assert tomllib.loads(found.manifest)["python"] == Path(os.path.abspath(python)).as_posix()


def link_folder(link: Path, target: Path) -> None:
    """A junction on Windows, which needs no rights, and a symlink elsewhere."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("direction", ["into the repo", "out of the repo"])
def test_a_linked_folder_on_the_path_does_not_bring_in_the_repos_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, direction: str
) -> None:
    root = git_repo(tmp_path)
    if direction == "into the repo":
        plant_git(root / "bin")
        entry = tmp_path / "tools"
        link_folder(entry, root / "bin")
    else:  # an entry inside the repo is refused even when it leads elsewhere
        plant_git(tmp_path / "outside")
        entry = root / "bin"
        link_folder(entry, tmp_path / "outside")
    monkeypatch.setenv("PATH", str(entry) + os.pathsep + os.environ["PATH"])

    found = draft(root, python=sys.executable)

    assert [candidate.call for candidate in found.candidates["retrieve"]] == ["a:search"]
    assert not list(tmp_path.rglob("git.ran"))


# --- a class with an abstract method left can't be built ----------------------------------------------------

BASE_RETRIEVER = """
from abc import ABC, abstractmethod

class BaseRetriever(ABC):
    @abstractmethod
    def _search(self, query): ...
    def retrieve(self, query): ...
"""
DENSE_RETRIEVER = """
from rag.base import BaseRetriever

class DenseRetriever(BaseRetriever):
    def _search(self, query): ...
    def retrieve(self, query): ...
"""


def test_a_concrete_class_ranks_above_its_abstract_base(tmp_path: Path) -> None:
    root = repo(tmp_path, {"rag/base.py": BASE_RETRIEVER, "rag/dense.py": DENSE_RETRIEVER})

    found = draft(root, python=sys.executable)

    assert load(found, tmp_path).stages["retrieve"].call == "rag.dense:DenseRetriever().retrieve"
    assert "# also possible: rag.base:BaseRetriever().retrieve" in found.manifest


@pytest.mark.parametrize(
    "header",
    [
        "class Retriever(ABC):\n    @abstractmethod\n    def _search(self): ...\n",
        "class Retriever(abc.ABC):\n    @abc.abstractmethod\n    def _search(self): ...\n",
        "class Retriever(ABC):\n    @property\n    @abstractmethod\n    def index(self): ...\n",
        "class Retriever(metaclass=ABCMeta):\n    @abstractmethod\n    def _search(self): ...\n",
        "class Top(ABC):\n    @abstractmethod\n    def _search(self): ...\nclass Middle(Top):\n    pass\n"
        "class Retriever(Middle):\n",
        "class Top(ABC):\n    @abstractmethod\n    def _search(self): ...\nclass Mixin:\n    pass\n"
        "class Retriever(Mixin, Top):\n",
    ],
    ids=["plain", "abc.", "property", "metaclass", "two levels up", "one of two bases"],
)
def test_an_abstract_class_alone_is_commented_out_and_said_why(tmp_path: Path, header: str) -> None:
    found = draft(repo(tmp_path, {"r.py": header + RETRIEVES}), python=sys.executable)

    assert '# call = "r:Retriever().retrieve"' in found.manifest
    said = "seems to have abstract methods left"
    for text in (found.manifest, "\n".join(found.notes)):
        line = next(line for line in text.splitlines() if said in line)
        assert "lyra check" in line
    assert any("won't load" in note for note in found.notes)


@pytest.mark.parametrize(
    "body",
    [
        "class Retriever(Top):\n    def _search(self): ...\n",
        "class Retriever(Top):\n    _search = shared\n",
        "class Mixin:\n    def _search(self): ...\nclass Retriever(Mixin, Top):\n",
    ],
    ids=["a method", "an assignment", "a mixin"],
)
def test_an_abstract_method_that_is_written_somewhere_is_not_left(tmp_path: Path, body: str) -> None:
    top = "class Top(ABC):\n    @abstractmethod\n    def _search(self): ...\n"

    found = draft(repo(tmp_path, {"r.py": top + body + RETRIEVES}), python=sys.executable)

    assert "abstract methods" not in found.manifest
    assert load(found, tmp_path).stages["retrieve"].call == "r:Retriever().retrieve"


def test_a_static_method_of_an_abstract_class_needs_nothing_built(tmp_path: Path) -> None:
    text = "class Retriever(ABC):\n    @abstractmethod\n    def _x(self): ...\n    @staticmethod\n    def search(query): ..."

    found = draft(repo(tmp_path, {"r.py": text}), python=sys.executable)

    assert load(found, tmp_path).stages["retrieve"].call == "r:Retriever.search"


# --- constructors, again ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "header",
    [
        "from pydantic.dataclasses import dataclass\n@dataclass\n",
        "import pydantic\n@pydantic.dataclasses.dataclass\n",
        "from pydantic import dataclasses\n@dataclasses.dataclass\n",
    ],
    ids=["from", "import", "module"],
)
def test_a_pydantic_dataclass_reads_the_annotated_default(tmp_path: Path, header: str) -> None:
    source = header + "class Retriever:\n    top_k: Annotated[int, Field(default=5)]\n" + RETRIEVES

    found = draft(repo(tmp_path, {"r.py": source}), python=sys.executable)

    assert found.candidates["retrieve"][0].needs == ()
    assert found.candidates["retrieve"][0].unread is None


DATACLASS_PAIR = "@dataclass\nclass Base:\n    {base}\n@dataclass\nclass Retriever(Base):\n    top_k: int\n"
MODEL_PAIR = "from pydantic import BaseModel\nclass Base(BaseModel):\n    top_k: int = 5\nclass Retriever(Base):\n    top_k: int\n"


@pytest.mark.parametrize(
    ("source", "needs"),
    [
        (DATACLASS_PAIR.format(base="top_k: int = 5"), ()),
        (DATACLASS_PAIR.format(base="top_k: int"), ("top_k",)),
        (MODEL_PAIR, ("top_k",)),
        ("class Retriever:\n    def __init__(self, *, store, k=5): ...\n", ("store",)),
        ("class Retriever(ABC):\n    def __init__(self, top_k=5, **kwargs): ...\n", ()),
        ("class Retriever(abc.ABC, Generic[T]):\n    def __init__(self, *args): ...\n", ()),
        # What a name was before the class line is what its base is.
        ("from pkg.one import Base\nclass Retriever(Base):\n    pass\nBase = None\nclass Retriever(Base):\n", None),
        ("from pkg.one import Base\nclass Retriever(Base):\n" + RETRIEVES + "Base = None\nclass Other:\n", ("one",)),
    ],
    ids=[
        "redeclared over a default",
        "redeclared over none",
        "redeclared in a model",
        "keyword only",
        "kwargs under ABC",
        "args under ABC and Generic",
        "rebound before",
        "rebound after",
    ],
)
def test_what_the_source_says_about_a_constructor(tmp_path: Path, source: str, needs: tuple[str, ...] | None) -> None:
    root = repo(tmp_path, {**TWO_BASES, "r.py": source + RETRIEVES})

    best = draft(root, python=sys.executable).candidates["retrieve"]
    ours = next(candidate for candidate in best if candidate.call == "r:Retriever().retrieve")

    assert (
        (ours.needs, ours.unread is None) == ((), False)
        if needs is None
        else (ours.needs, ours.unread) == (needs, None)
    )


@pytest.mark.parametrize(
    "source",
    [
        "@registry.add\n@dataclass\nclass Base:\n    a: int\n@dataclass\nclass Retriever(Base):\n",
        "from pydantic import BaseModel\nclass Base(BaseModel):\n    def __new__(cls): ...\nclass Retriever(Base):\n",
    ],
    ids=["dataclass", "pydantic"],
)
def test_a_doubt_about_a_base_reaches_the_fields_that_come_from_it(tmp_path: Path, source: str) -> None:
    assert_unsure(tmp_path, {"r.py": source + RETRIEVES}, "lyra check")


def test_every_claim_about_a_constructor_is_a_guess_that_names_the_test(tmp_path: Path) -> None:
    files = {
        "a.py": "class Retriever:\n    def __init__(self, config): ...\n    def retrieve(self, query): ...\n",
        "b.py": "class Retriever:\n    def __init__(self, store): ...\n    def retrieve(self, query): ...\n",
        "c.py": "class Reranker(Outside):\n    def rerank(self, query, documents): ...\n",
    }

    found = draft(repo(tmp_path, files), python=sys.executable)

    claims = [line for line in [*found.manifest.splitlines(), *found.notes] if "Retriever()" in line and "need" in line]
    claims += [line for line in [*found.manifest.splitlines(), *found.notes] if "Reranker() may" in line]
    assert claims
    assert all(("seems to need" in line or "may need" in line) and "lyra check" in line for line in claims)
    assert "seems to need store" in next(line for line in found.manifest.splitlines() if "also possible" in line)


def test_a_method_is_inherited_from_the_base_the_import_names(tmp_path: Path) -> None:
    files = {
        "a.py": "class Base:\n    def search(self, query): ...\n",
        "b.py": "class Base:\n    pass\n",
        "from_b.py": "from b import Base\nclass Plain(Base):\n    pass\n",
        "from_a.py": "from a import Base as Root\nclass Store(Root):\n    pass\n",
    }

    said = "\n".join(draft(repo(tmp_path, files), python=sys.executable).notes)

    assert "Store inherits search from Base" in said
    assert "Plain inherits" not in said


def test_a_src_layout_is_not_called_unscanned(tmp_path: Path) -> None:
    files = {"src/rag/base.py": "class Base: ...\n", "src/rag/r.py": "from rag.base import Base\n" + SUB}

    assert_unsure(tmp_path, files, "rag.base.Base")
    found = draft(tmp_path / "target", python=sys.executable)
    assert "isn't in the scanned files" not in found.manifest
    assert "module path from the root" in found.manifest


@pytest.mark.timeout(30)
def test_a_very_long_chain_of_bases_does_not_hang(tmp_path: Path) -> None:
    text = "class C0:\n    def search(self, query): ...\n"
    text += "".join(f"class C{i}(C{i - 1}):\n    def search(self, query): ...\n" for i in range(1, 3000))

    found = draft(repo(tmp_path, {"a.py": text}), python=sys.executable)

    last = next(candidate for candidate in found.candidates["retrieve"] if candidate.class_name == "C2999")
    assert last.unread and "too many" in last.unread
