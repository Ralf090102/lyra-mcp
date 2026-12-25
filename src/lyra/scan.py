"""Draft a project's manifest from its source.

Target code is only ever read as text and parsed with `ast`: nothing here imports or runs it.
"""

from __future__ import annotations

import ast
import keyword
import os
import re
import subprocess
import warnings
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from lyra.errors import InputError
from lyra.manifest import HOOKS_MODULE, NAME
from lyra.models import KIND_INPUTS, StageKind

# `lyra check` refuses this, so that nobody records a question their data can't answer.
PLACEHOLDER_QUERY = "REPLACE ME with a question this data can answer"

KINDS: tuple[StageKind, ...] = ("retrieve", "rerank", "generate", "evaluate")
MAX_BYTES = 1_000_000
SKIPPED_FOLDERS = frozenset(("tests", "test", "docs", "doc", "examples", "example", "migrations"))
UNWALKED_FOLDERS = frozenset(("venv", "env", "node_modules", "site-packages", "build", "dist", "__pycache__"))
RUNNERS_UP = 3

# Function names per kind: (the exact ones, the prefixes).
NAMES: dict[StageKind, tuple[frozenset[str], tuple[str, ...]]] = {
    "retrieve": (frozenset(("retrieve", "query", "search", "similarity_search", "invoke")), ("similarity_search",)),
    "rerank": (frozenset(("rerank",)), ("rerank",)),
    "generate": (frozenset(("generate", "answer", "ask")), ("generate",)),
    "evaluate": (frozenset(("evaluate", "score")), ("evaluate", "score")),
}
WORDS: dict[StageKind, str] = {"retrieve": "Retriev", "rerank": "Rerank", "generate": "Generat", "evaluate": "Evaluat"}

# Parameter names that can take each canonical input, the likeliest first.
QUERY_PARAMS = ("query", "question", "query_text", "text", "input", "str_or_query_bundle")
DOCUMENT_PARAMS = ("documents", "search_results", "results", "nodes", "docs", "passages")
CONTEXT_PARAMS = (*DOCUMENT_PARAMS, "contexts")  # for stages that may be given the retrieved documents
PARAMS: dict[StageKind, dict[str, tuple[str, ...]]] = {
    "retrieve": {"query": QUERY_PARAMS},
    "rerank": {"query": QUERY_PARAMS, "documents": DOCUMENT_PARAMS},
    "generate": {"query": QUERY_PARAMS, "documents": CONTEXT_PARAMS},
    "evaluate": {
        "query": QUERY_PARAMS,
        "answer": ("answer", "response", "prediction"),
        "reference": ("reference", "ground_truth", "expected"),
        "documents": CONTEXT_PARAMS,
    },
}


@dataclass(frozen=True)
class Parameter:
    name: str
    annotation: str | None
    default: str | None  # as source text; None: the caller has to give it


@dataclass(frozen=True)
class Candidate:
    """A function that could be a stage."""

    kind: StageKind
    call: str
    file: str  # relative to the root, with forward slashes
    line: int
    function: str
    class_name: str | None
    input: dict[str, str]  # canonical name -> parameter
    params: tuple[Parameter, ...]
    needs: tuple[str, ...]  # what its constructor requires


@dataclass(frozen=True)
class _Class:
    name: str
    bases: tuple[str, ...]
    methods: frozenset[str]
    where: str  # file:line


@dataclass(frozen=True)
class Draft:
    manifest: str  # TOML text
    notes: list[str]  # what was skipped, and what needs a decision
    candidates: dict[StageKind, list[Candidate]]  # per kind, the best first


# --- ranking --------------------------------------------------------------------------------------------------


def _takes_dicts(candidate: Candidate) -> int:
    """For a reranker: 2 when its documents are annotated as dicts, 1 when that isn't said, 0 for another type."""
    if candidate.kind != "rerank":
        return 0
    name = candidate.input["documents"]
    annotation = next(param.annotation for param in candidate.params if param.name == name)
    words = set(re.findall(r"[A-Za-z_]+", annotation or ""))
    if words & {"dict", "Dict", "Mapping"}:
        return 2
    return 0 if words - {"list", "List", "Sequence", "Iterable", "Optional", "Union", "None", "Any", "typing"} else 1


# Candidates are compared by these rules in order; an earlier one outweighs all that follow.
# A higher number is better. Equal candidates stay in file and line order.
RULES: tuple[tuple[str, Callable[[Candidate], int]], ...] = (
    ("takes the documents as Lyra sends them: dicts", _takes_dicts),
    ("has one of the kind's exact names", lambda c: c.function in NAMES[c.kind][0]),
    ("its class is named for the kind", lambda c: WORDS[c.kind] in (c.class_name or "")),
    ("its path is named for the kind", lambda c: WORDS[c.kind].lower() in c.file.lower()),
    ("takes the query first", lambda c: bool(c.params) and c.params[0].name in QUERY_PARAMS),
    ("can be called without building it from arguments", lambda c: not c.needs),
)


def _rank(candidate: Candidate) -> tuple[object, ...]:
    return (*(-rule(candidate) for _, rule in RULES), candidate.file, candidate.line)


# --- which files ----------------------------------------------------------------------------------------------


def _tracked(root: Path, notes: list[str]) -> list[str] | None:
    """What git tracks, or None when the folder has to be walked."""
    if not (root / ".git").exists():
        return None
    # fsmonitor is a program named by the repo's own config; listing files mustn't start it.
    command = ["git", "-c", "core.fsmonitor=false", "-C", str(root), "ls-files", "-z", "--", "*.py"]
    try:
        listed = subprocess.run(command, capture_output=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        notes.append(f"git couldn't list the files, so the folder was walked, untracked files included: {error}")
        return None
    return [name for name in listed.stdout.decode("utf-8", "surrogateescape").split("\0") if name]


def _walked(root: Path) -> Iterator[str]:
    for folder, folders, files in os.walk(root):
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".")
            and name not in UNWALKED_FOLDERS
            and not (Path(folder) / name / "pyvenv.cfg").exists()
        )
        for name in files:
            if name.endswith(".py"):
                yield (Path(folder) / name).relative_to(root).as_posix()


def _python_files(root: Path, notes: list[str]) -> list[str]:
    tracked = _tracked(root, notes)
    names = _walked(root) if tracked is None else tracked
    return sorted(name for name in names if not SKIPPED_FOLDERS.intersection(name.split("/")[:-1]))


def _module(file: str) -> str | None:
    """The import path of a file, or None when it can't be imported by name."""
    parts = file.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts.pop()
    if not parts or not all(part.isidentifier() and not keyword.iskeyword(part) for part in parts):
        return None
    module = ".".join(parts)
    return None if module == HOOKS_MODULE else module  # `hooks:` means the manifest's own file


def _listing(files: list[str]) -> str:
    return ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")


def _parsed(root: Path, notes: list[str]) -> Iterator[tuple[str, str, ast.Module]]:
    """(file, module, tree) of every file that can be read; the others are counted in `notes`."""
    unnameable: list[str] = []
    large: list[str] = []
    broken: list[str] = []
    for file in _python_files(root, notes):
        module = _module(file)
        if module is None:
            unnameable.append(file)
            continue
        try:
            path = root / file
            if path.stat().st_size > MAX_BYTES:
                large.append(file)
                continue
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(path.read_bytes(), filename=file)
        except (OSError, SyntaxError, ValueError, RecursionError):
            broken.append(file)
            continue
        yield file, module, tree
    for files, why in (
        (unnameable, "whose path can't be imported by name (load them in a hook)"),
        (large, "over 1 MB"),
        (broken, "that couldn't be read or have a syntax error"),
    ):
        if files:
            notes.append(f"skipped {len(files)} file(s) {why}: {_listing(files)}")


# --- reading definitions --------------------------------------------------------------------------------------

_Function = ast.FunctionDef | ast.AsyncFunctionDef


def _last_name(node: ast.expr) -> str:
    """`abc.abstractmethod` and `dataclass(frozen=True)` by their last name."""
    if isinstance(node, ast.Call):
        node = node.func
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _parameters(function: _Function, bound: bool) -> tuple[Parameter, ...]:
    """Those that can be given by name. `bound`: the first one is `self` or `cls`."""
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    pairs = list(zip(positional, defaults, strict=True))[1 if bound else 0 :]
    skip = max(len(args.posonlyargs) - (1 if bound else 0), 0)
    pairs = pairs[skip:] + list(zip(args.kwonlyargs, args.kw_defaults, strict=True))
    return tuple(
        Parameter(
            arg.arg,
            None if arg.annotation is None else ast.unparse(arg.annotation),
            None if default is None else ast.unparse(default),
        )
        for arg, default in pairs
    )


def _needs(node: ast.ClassDef) -> tuple[str, ...]:
    """What `Class()` would lack, as far as the class itself shows."""
    for item in node.body:
        if isinstance(item, ast.FunctionDef) and item.name == "__init__":
            args = item.args
            positional = [*args.posonlyargs, *args.args][1:]
            required = positional[: max(len(positional) - len(args.defaults), 0)]
            required += [arg for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True) if default is None]
            return tuple(arg.arg for arg in required)
    if any(_last_name(decorator) == "dataclass" for decorator in node.decorator_list):
        return tuple(
            item.target.id
            for item in node.body
            if isinstance(item, ast.AnnAssign) and item.value is None and isinstance(item.target, ast.Name)
        )
    return ()


def _definitions(tree: ast.Module, module: str) -> Iterator[tuple[str, _Function, ast.ClassDef | None, bool]]:
    """(call, function, class, is a method of an instance) for every public function and method."""
    for node in tree.body:
        if isinstance(node, _Function) and not node.name.startswith("_"):
            yield f"{module}:{node.name}", node, None, False
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            if "Protocol" in map(_last_name, node.bases):
                continue
            for item in node.body:
                if not isinstance(item, _Function) or item.name.startswith("_"):
                    continue
                decorators = {_last_name(decorator) for decorator in item.decorator_list}
                if decorators & {"abstractmethod", "property", "cached_property", "overload", "setter"}:
                    continue
                if decorators & {"staticmethod", "classmethod"}:
                    yield f"{module}:{node.name}.{item.name}", item, node, "classmethod" in decorators
                else:
                    yield f"{module}:{node.name}().{item.name}", item, node, True


def _kinds(function: str) -> Iterator[StageKind]:
    for kind in KINDS:
        exact, prefixes = NAMES[kind]
        if function in exact or function.startswith(prefixes):
            yield kind


def _inputs(kind: StageKind, params: tuple[Parameter, ...]) -> dict[str, str] | None:
    """Which parameter takes each canonical input, or None if a required one has no place."""
    found: dict[str, str] = {}
    names = [param.name for param in params]
    for canonical, accepted in PARAMS[kind].items():
        free = [name for name in names if name in accepted and name not in found.values()]
        if free:
            # The first parameter wins when it fits; otherwise the likeliest name.
            found[canonical] = names[0] if names[0] in free else min(free, key=accepted.index)
        elif KIND_INPUTS[kind][canonical]:
            return None
    return found


def _classes(tree: ast.Module, file: str) -> Iterator[_Class]:
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = frozenset(item.name for item in node.body if isinstance(item, _Function))
            bases = tuple(_last_name(base) for base in node.bases)
            yield _Class(node.name, bases, methods, f"{file}:{node.lineno}")


def _inherited(classes: list[_Class], candidates: dict[StageKind, list[Candidate]]) -> Iterator[str]:
    """Methods a class only gets from a base: said, not followed."""
    defined = {found.name for found in classes}
    for found in classes:
        for base in found.bases:
            for kind in KINDS:
                theirs = sorted({c.function for c in candidates[kind] if c.class_name == base} - found.methods)
                if theirs:
                    yield (
                        f"{found.where}: {found.name} inherits {', '.join(theirs)} from {base}; "
                        "an inherited method isn't drafted"
                    )
                word = WORDS[kind]
                # A base from a library, named for the kind, as its class is.
                if base not in defined and word in base and word in found.name:
                    if not any(c.class_name == found.name for c in candidates[kind]):
                        yield (
                            f"{found.where}: {found.name} has no {kind} method of its own; "
                            f"what it inherits from {base} isn't followed"
                        )


def _candidates(root: Path, notes: list[str]) -> dict[StageKind, list[Candidate]]:
    by_call: dict[tuple[StageKind, str], Candidate] = {}
    classes: list[_Class] = []
    for file, module, tree in _parsed(root, notes):
        classes += _classes(tree, file)
        for call, function, owner, bound in _definitions(tree, module):
            for kind in _kinds(function.name):
                params = _parameters(function, bound)
                given = _inputs(kind, params)
                if given is None:
                    continue
                needs = _needs(owner) if owner and f"{owner.name}()" in call else ()
                by_call[kind, call] = Candidate(
                    kind,
                    call,
                    file,
                    function.lineno,
                    function.name,
                    owner.name if owner else None,
                    given,
                    params,
                    needs,
                )
    ranked = {kind: sorted((c for (of, _), c in by_call.items() if of == kind), key=_rank) for kind in KINDS}
    notes += _inherited(classes, ranked)
    return ranked


# --- writing --------------------------------------------------------------------------------------------------


def _toml(text: str) -> str:
    """A TOML basic string."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + re.sub(r"[\x00-\x1f\x7f]", lambda match: f"\\u{ord(match[0]):04x}", escaped) + '"'


def _comment(text: str) -> str:
    return "# " + re.sub(r"[\x00-\x1f\x7f]", " ", text)


def _other_params(candidate: Candidate) -> str:
    mapped = set(candidate.input.values())
    others = [param for param in candidate.params if param.name not in mapped]
    return ", ".join(
        f"{param.name} (required)" if param.default is None else f"{param.name} = {param.default[:60]}"
        for param in others
    )


def _stage(candidate: Candidate) -> list[str]:
    lines = [
        f"[stages.{candidate.kind}]",
        f"kind = {_toml(candidate.kind)}",
        f"call = {_toml(candidate.call)}",
        "input = { " + ", ".join(f"{name} = {_toml(param)}" for name, param in candidate.input.items()) + " }",
    ]
    others = _other_params(candidate)
    if others:
        lines.append(_comment(f"can go in args: {others}"))
    lines.append("args = {}")
    return lines


def _changes_shape(param: str) -> bool:
    """Parameters that could change what comes back, and so trip the result mapping."""
    return param in ("formatted", "stream") or param.startswith(("return_", "include_", "as_"))


def _section(kind: StageKind, ranked: list[Candidate], notes: list[str]) -> tuple[list[str], bool]:
    """The lines for one kind, and whether its stage is active."""
    best, *rest = ranked
    lines = ["", _comment(f"{kind}: {best.file}:{best.line}")]
    flagged = ", ".join(
        param.name if param.default is None else f"{param.name} = {param.default[:60]}"
        for param in best.params
        if _changes_shape(param.name)
    )
    if flagged:
        lines.append(_comment(f"check {flagged}: it can change the shape of the result"))
        notes.append(f"{kind}: check {flagged} of {best.call}; it can change the shape of the result")
    stage = _stage(best)
    if best.needs:
        why = f"{best.class_name}() needs {', '.join(best.needs)}, so this takes a hook"
        lines.append(_comment(why))
        notes.append(f"{kind}: {best.call} ({best.file}:{best.line}) is commented out: {why}")
        stage = [_comment(line.removeprefix("# ")) for line in stage]
    lines += stage
    for other in rest[:RUNNERS_UP]:
        needs = f", needs {', '.join(other.needs)} to be built" if other.needs else ""
        lines.append(_comment(f"also possible: {other.call} ({other.file}:{other.line}){needs}"))
    return lines, not best.needs


TEMPLATE = """
# No function was found to draft a stage from. A template:
# [stages.retrieve]
# kind = "retrieve"
# call = "package.module:ClassName().method"
# input = { query = "name_of_its_query_parameter" }
""".splitlines()


def _python_note(root: Path, python: Path | None) -> str | None:
    if python is None:
        venv = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        return None if venv.is_file() else f"there is no {venv}; pass --python with the target's interpreter"
    return None if python.is_file() else f"no such file: {python}; pass --python with the target's interpreter"


def _draft_name(root: Path, name: str | None) -> str:
    if name is None:
        return re.sub(r"[^a-z0-9_-]+", "-", root.name.lower()).strip("-_") or "project"
    if not NAME.match(name):
        raise InputError(f"{name!r} can't be a project name; use lower-case letters, digits, `-` and `_`")
    return name


def draft(root: Path | str, name: str | None = None, python: Path | str | None = None) -> Draft:
    """Read a repo and propose its manifest."""
    root = Path(os.path.abspath(Path(root).expanduser()))
    if not root.is_dir():
        raise InputError(f"no such folder: {root}")
    notes: list[str] = []
    candidates = _candidates(root, notes)
    if python is not None:
        python = Path(os.path.abspath(Path(python).expanduser()))
    problem = _python_note(root, python)
    if problem:
        notes.append(problem)

    lines = ["schema = 1", f"name = {_toml(_draft_name(root, name))}", f"root = {_toml(root.as_posix())}"]
    if python is not None:
        lines.append(f"python = {_toml(python.as_posix())}")
    active: list[StageKind] = []
    for kind in KINDS:
        if candidates[kind]:
            section, is_active = _section(kind, candidates[kind], notes)
            lines += section
            if is_active:
                active.append(kind)
    if not any(candidates.values()):
        lines += TEMPLATE
        notes.append("no stage was found; write one from the template in the manifest")
    elif not active:
        notes.append("no stage is active yet, so the manifest won't load until a hook makes one")
    if "retrieve" in active and "rerank" in active:
        lines += ["", "[pipelines.query]", 'steps = ["retrieve", "rerank"]']
    lines += ["", "[check]", f"query = {_toml(PLACEHOLDER_QUERY)}"]
    return Draft("\n".join(lines) + "\n", notes, candidates)
