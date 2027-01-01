"""Reading a project's manifest: everything that can be wrong is said at load, before any target code runs."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from lyra.errors import ManifestError, NotFoundError
from lyra.manifest import BrokenManifest, Manifest, load_all, load_manifest, lyra_home, pipeline_inputs, split_call
from tests.toy import TOY_ROOT, make_home


def write(tmp_path: Path, body: str, name: str = "demo", head: str | None = None) -> Path:
    projects = tmp_path / "projects"
    projects.mkdir(exist_ok=True)
    top = head if head is not None else f"root = '{TOY_ROOT.as_posix()}'\npython = '{Path(sys.executable).as_posix()}'"
    path = projects / f"{name}.toml"
    path.write_text(f'schema = 1\nname = "{name}"\n{top}\n{body}', encoding="utf-8")
    return path


def problems(path: Path) -> str:
    with pytest.raises(ManifestError) as caught:
        load_manifest(path)
    return "\n".join(caught.value.problems)


RETRIEVE = """
[stages.retrieve]
kind = "retrieve"
call = "toy.search:Retriever().query"
input = { query = "query_text" }
"""


EVALUATE = """
[stages.evaluate]
kind = "evaluate"
call = "toy.answer:evaluate"
input = { answer = "answer" }
"""


def test_a_full_manifest_loads_with_its_defaults(tmp_path: Path) -> None:
    manifest = load_manifest(make_home(tmp_path) / "projects" / "toy.toml")
    stage = manifest.stages["retrieve"]
    assert (stage.name, stage.kind, stage.args) == ("retrieve", "retrieve", {"k": 3})
    assert (stage.timeout_s, stage.cold_timeout_s, manifest.idle_timeout_s) == (60, 300, 900)
    assert manifest.root == TOY_ROOT and manifest.hooks is not None and manifest.hooks.is_file()
    assert manifest.pipelines["full"].steps == ["retrieve", "rerank", "generate", "evaluate"]


def test_every_mistake_is_reported_at_once(tmp_path: Path) -> None:
    text = problems(
        write(
            tmp_path,
            """
colour = "red"
[stages.a]
kind = "retreive"
call = "toy.search:Retriever().query"
input = { query = "query_text" }
[stages.b]
kind = "rerank"
call = "toy.search:Reranker().rerank"
input = { query = "query" }
[stages.c]
kind = "retrieve"
call = "toy.search:Retriever().query()"
input = { query = "query_text" }
args = { query_text = "x" }
[stages.d]
kind = "retrieve"
input = { query = "q" }
[pipelines.p]
steps = ["a", "nope", "a"]
""",
        )
    )
    for part in (
        "colour",
        "stages.a.kind",
        "stages.b.input",
        "stages.c.call",
        "stages.c.args",
        "stages.d",
        "nope",
        "twice",
    ):
        assert part in text, f"{part!r} is missing from:\n{text}"
    assert all(line.startswith("demo.toml: ") for line in text.splitlines())


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (RETRIEVE + 'url = "http://localhost/x"\n', "either `call` or `url`"),
        (RETRIEVE + 'headers = { A = "b" }\n', "headers"),
        (RETRIEVE.replace("query = ", "question = "), "question"),
        (RETRIEVE.replace("toy.search:Retriever().query", "hooks:retrieve"), "hooks"),
        (RETRIEVE.replace("toy.search:", "src/[3] ragas/x.py:"), "hook"),
        (RETRIEVE + "timeout_s = 0\n", "timeout_s"),
        (RETRIEVE + "[pipelines.p]\nsteps = []\n", "pipelines.p.steps"),
        ("", "stages"),
        (RETRIEVE + 'output = { document = "0" }\n', "document"),
        (RETRIEVE + 'lower_is_better = ["errors"]\n', "retrieve.lower_is_better: only an evaluate stage has scores"),
        (EVALUATE + "lower_is_better = []\n", "evaluate.lower_is_better: names no score"),
        (EVALUATE + 'lower_is_better = ["a", "b", "a"]\n', "evaluate.lower_is_better: 'a' is listed twice"),
        (EVALUATE + 'lower_is_better = "errors"\n', "evaluate.lower_is_better: Input should be a valid list"),
        (
            EVALUATE + 'output = { given = "x" }\n',
            "evaluate.output.given: only a generate stage has a model that is given something",
        ),
        (EVALUATE.replace('kind = "evaluate"', 'kind = ["evaluate"]') + 'output = { given = "x" }\n', "evaluate.kind"),
        (EVALUATE.replace('kind = "evaluate"', "kind = {}") + 'lower_is_better = ["a"]\n', "evaluate.kind"),
        (RETRIEVE.replace('kind = "retrieve"', 'kind = "rerank"').replace("}", ', documents = "query_text" }'), "both"),
    ],
)
def test_single_mistakes(tmp_path: Path, body: str, expected: str) -> None:
    assert expected in problems(write(tmp_path, body))


VARIANTS = """
[pipelines.query]
steps = ["retrieve"]
[variants.wide]
args = { retrieve = { k = 20, since = 2026-12-27 } }
[variants.strict]
pipeline = "query"
env = { THRESHOLD = "0.5" }
"""


def test_variants_are_read(tmp_path: Path) -> None:
    variants = load_manifest(write(tmp_path, RETRIEVE + VARIANTS)).variants
    assert list(variants) == ["wide", "strict"]
    wide, strict = variants.values()
    assert (wide.pipeline, wide.args, wide.env) == (None, {"retrieve": {"k": 20, "since": "2026-12-27"}}, {})
    assert (strict.pipeline, strict.args, strict.env) == ("query", {}, {"THRESHOLD": "0.5"})
    assert load_manifest(write(tmp_path, RETRIEVE)).variants == {}


def test_every_mistake_in_the_variants_is_reported_at_once(tmp_path: Path) -> None:
    text = problems(
        write(
            tmp_path,
            RETRIEVE
            + """
[variants.a]
pipeline = "nope"
[variants.b]
args = { rerank = { top_k = 1 } }
[variants.c]
args = { retrieve = { query_text = "x" } }
[variants.d]
arg = { retrieve = { k = 1 } }
[variants.before]
args = { retrieve = { k = 1 } }
[variants.Wide]
args = { retrieve = { k = 1 } }
[variants.e]
args = { retrieve = 5 }
[variants.f]
args = {}
[variants.g]
env = { N = 1 }
""",
        )
    )
    assert text.splitlines() == [
        "demo.toml: variants.a.pipeline: there is no pipeline 'nope'. Known: none",
        "demo.toml: variants.b.args.rerank: there is no such stage. Known: retrieve",
        "demo.toml: variants.c.args.retrieve.query_text: already filled by `input`",
        "demo.toml: variants.d: changes nothing. It needs `pipeline`, `args` or `env`",
        "demo.toml: variants.d.arg: unknown key",
        "demo.toml: variants.before: this name has a meaning of its own in a comparison; use another",
        "demo.toml: variants.Wide: variant names use lower-case letters, digits, `-` and `_`",
        "demo.toml: variants.e.args.retrieve: Input should be a valid dictionary",
        "demo.toml: variants.f: changes nothing. It needs `pipeline`, `args` or `env`",
        "demo.toml: variants.g.env.N: Input should be a valid string",
    ]


def test_env_in_a_variant_needs_a_process(tmp_path: Path) -> None:
    body = '[stages.s]\nkind = "retrieve"\nurl = "http://127.0.0.1:1/q"\ninput = { query = "q" }\n'
    text = problems(write(tmp_path, body + '[variants.v]\nenv = { A = "b" }\n', head=""))
    assert text == "demo.toml: variants.v.env: no stage has a `call`, so there is no process that could get it"


def test_paths_are_checked(tmp_path: Path) -> None:
    text = problems(
        write(tmp_path, RETRIEVE, head="root = 'C:/not/here'\npython = 'C:/no/python.exe'\nhooks = 'gone.py'")
    )
    assert "root" in text and "python" in text and "gone.py" in text
    assert "absolute" in problems(write(tmp_path, RETRIEVE, head="root = 'relative/folder'"))


def test_the_default_python_is_the_targets_venv(tmp_path: Path) -> None:
    root = tmp_path / "target"
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    path = write(tmp_path, RETRIEVE, head=f"root = '{root.as_posix()}'")
    assert "python" in problems(path)
    python.touch()
    assert load_manifest(path).python == python


def test_an_http_project_needs_no_root(tmp_path: Path) -> None:
    body = '[stages.s]\nkind = "retrieve"\nurl = "http://127.0.0.1:1/q"\ninput = { query = "q" }\nheaders = { A = "Bearer ${UNSET_X}" }\n'
    stage = load_manifest(write(tmp_path, body, head="")).stages["s"]
    assert stage.url == "http://127.0.0.1:1/q" and stage.headers == {"A": "Bearer ${UNSET_X}"}
    assert "http" in problems(write(tmp_path, body.replace("http://", "file://"), head=""))


@pytest.mark.parametrize("url", ["http://[::1/q", "http://127.0.0.1:port/q", "http://127.0.0.1:99999/q", "http:///q"])
def test_an_address_that_isnt_one(tmp_path: Path, url: str) -> None:
    body = f'[stages.s]\nkind = "retrieve"\nurl = "{url}"\ninput = {{ query = "q" }}\n'
    assert "stages.s.url" in problems(write(tmp_path, body, head=""))


def test_a_password_in_an_address_is_refused_without_repeating_it(tmp_path: Path) -> None:
    body = '[stages.s]\nkind = "retrieve"\nurl = "http://me:hunter2@localhost/q"\ninput = { query = "q" }\n'
    text = problems(write(tmp_path, body, head=""))
    assert "stages.s.url" in text and "headers" in text and "hunter2" not in text


def test_the_name_is_the_file_name(tmp_path: Path) -> None:
    path = write(tmp_path, RETRIEVE)
    path.rename(path.with_name("other.toml"))
    assert "other" in problems(path.with_name("other.toml"))


def test_text_that_is_not_toml_and_a_byte_order_mark(tmp_path: Path) -> None:
    path = write(tmp_path, RETRIEVE)
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert load_manifest(path).name == "demo"
    for text in ("name = ", "name = " + "[" * 5000):
        path.write_text(text, encoding="utf-8")
        assert "TOML" in problems(path)


def test_a_broken_manifest_does_not_hide_the_good_one(tmp_path: Path) -> None:
    home = make_home(tmp_path)
    write(home, "colour = 1", name="broken")
    broken, good = load_all(home)
    assert isinstance(broken, BrokenManifest) and broken.name == "broken" and broken.problems
    assert isinstance(good, Manifest) and good.name == "toy"
    assert load_all(tmp_path / "nowhere") == []


def test_what_a_pipeline_needs_from_its_caller(tmp_path: Path) -> None:
    manifest = load_manifest(make_home(tmp_path) / "projects" / "toy.toml")
    assert pipeline_inputs(manifest, "query") == (["query"], [])
    assert pipeline_inputs(manifest, "full") == (["query"], ["reference"])
    with pytest.raises(NotFoundError, match="full, query"):
        pipeline_inputs(manifest, "other")


def test_a_step_that_ignores_the_retrieved_documents_is_noted(tmp_path: Path) -> None:
    body = (
        RETRIEVE
        + '[stages.g]\nkind = "generate"\ncall = "toy.x:f"\ninput = { query = "q" }\n[pipelines.p]\nsteps = ["retrieve", "g"]\n'
    )
    (note,) = load_manifest(write(tmp_path, body)).notes
    assert "g" in note and "documents" in note


def test_args_are_only_ever_arguments(tmp_path: Path) -> None:
    """D8: a name like `python` among the args stays an argument of the target's function."""
    manifest = load_manifest(write(tmp_path, RETRIEVE + 'args = { python = "evil.exe", root = "C:/" }\n'))
    assert manifest.python == Path(sys.executable) and manifest.root == TOY_ROOT
    assert manifest.stages["retrieve"].args == {"python": "evil.exe", "root": "C:/"}


def test_splitting_a_call() -> None:
    assert split_call("a.b:C().d") == ("a.b", [("C", True), ("d", False)])
    with pytest.raises(ValueError, match="without the last"):
        split_call("a.b:C().d()")


def test_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LYRA_HOME", str(tmp_path))
    assert lyra_home() == tmp_path
    monkeypatch.delenv("LYRA_HOME")
    assert lyra_home() == Path.home() / ".lyra"
    monkeypatch.setenv("LYRA_HOME", "some/home")  # a worker runs in another folder, so it needs the whole path
    assert lyra_home() == Path.cwd() / "some" / "home"


def test_what_the_model_may_do_without_a_source(tmp_path: Path) -> None:
    def table(text: str) -> Path:
        return write(tmp_path, RETRIEVE + text)

    assert load_manifest(table("")).answers.without_a_source == "say_so"
    assert load_manifest(table("[answers]\n")).answers.without_a_source == "say_so"
    own = load_manifest(table('[answers]\nwithout_a_source = "own_knowledge"\n'))
    assert own.answers.without_a_source == "own_knowledge"
    text = problems(table('[answers]\nwithout_a_source = "guess"\nother = 1\n'))
    assert "answers.without_a_source: Input should be 'say_so' or 'own_knowledge'" in text
    assert "answers.other: unknown key" in text
