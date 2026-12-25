"""Drafting a manifest from source. The repos are read as text; none of their code runs."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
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


def test_up_to_three_runners_up_are_comments_with_file_and_line(tmp_path: Path) -> None:
    root = repo(tmp_path, {f"{name}.py": "\ndef search(query): ...\n" for name in "abcde"})

    found = draft(root, python=sys.executable)

    assert load(found, tmp_path).stages["retrieve"].call == "a:search"
    for name in "bcd":
        assert f"# also possible: {name}:search ({name}.py:2)" in found.manifest
    assert "e:search" not in found.manifest
    assert [candidate.call for candidate in found.candidates["retrieve"]][-1] == "e:search"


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
    said = "Generator() needs config, client"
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
