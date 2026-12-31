"""A Lyra home whose `toy` project is the small RAG in tests/fixtures/toy_rag."""

from __future__ import annotations

import sys
from pathlib import Path

TOY_ROOT = Path(__file__).resolve().parent / "fixtures" / "toy_rag"

HOOKS = '''"""What a manifest can't say: the generator's constructor needs a config."""

from toy.answer import Config, Generator

_generators = {}


def generate(query, documents=None, model="toy-1", style="plain"):
    generator = _generators.setdefault(model, Generator(Config(model)))
    return generator.generate(query, [document["content"] for document in documents or []], style=style)
'''

MANIFEST = """schema = 1
name = "toy"
root = '{root}'
python = '{python}'
hooks = "toy_hooks.py"
env = {{ TOY_COUNTER = '{counter}' }}

[stages.retrieve]
kind = "retrieve"
call = "toy.search:Retriever().query"
input = {{ query = "query_text" }}
args = {{ k = 3 }}

[stages.rerank]
kind = "rerank"
call = "toy.search:Reranker().rerank"
input = {{ query = "query", documents = "search_results" }}

[stages.generate]
kind = "generate"
call = "hooks:generate"
input = {{ query = "query", documents = "documents" }}

[stages.evaluate]
kind = "evaluate"
call = "toy.answer:evaluate"
input = {{ answer = "answer", reference = "reference", documents = "contexts" }}

[pipelines.query]
steps = ["retrieve", "rerank"]

[pipelines.full]
steps = ["retrieve", "rerank", "generate", "evaluate"]

[check]
query = "Do cats purr or do dogs bark?"
reference = "Cats purr when they are happy"
"""


# A stage that changes the passages before its model sees them, as many a RAG does, and says so.
CITING = """
[stages.cite]
kind = "generate"
call = "hooks:cite"
input = { query = "query", documents = "documents" }
output = { given = "given" }

[pipelines.cited]
steps = ["retrieve", "rerank", "cite", "evaluate"]
"""
CITE = """

def cite(query, documents=None, style="plain"):
    given = [f"[From: {document['metadata']['source']}]\\n{document['content']}" for document in documents or []]
    generator = _generators.setdefault("toy-1", Generator(Config("toy-1")))
    return {"answer": generator.generate(query, given, style=style).answer, "given": given}
"""


def make_home(tmp_path: Path, root: Path = TOY_ROOT, python: str = sys.executable) -> Path:
    """Write the home and return it. Events the toy RAG records are read with `events`."""
    home = tmp_path / "lyra home"
    projects = home / "projects"
    projects.mkdir(parents=True)
    text = MANIFEST.format(
        root=root.as_posix(), python=Path(python).as_posix(), counter=(home / "events.txt").as_posix()
    )
    (projects / "toy.toml").write_text(text, encoding="utf-8")
    (projects / "toy_hooks.py").write_text(HOOKS, encoding="utf-8")
    return home


def events(home: Path) -> list[str]:
    file = home / "events.txt"
    return file.read_text(encoding="utf-8").splitlines() if file.exists() else []


def add_citing(home: Path) -> None:
    for name, more in (("toy.toml", CITING), ("toy_hooks.py", CITE)):
        file = home / "projects" / name
        file.write_text(file.read_text(encoding="utf-8") + more, encoding="utf-8")
