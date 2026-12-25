"""Draft a project's manifest from its source.

Target code is only ever read as text and parsed with `ast`: nothing here imports or runs it.
"""

from __future__ import annotations

import ast
import keyword
import os
import re
import stat
import subprocess
import warnings
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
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
# Bases that put nothing into a constructor.
EMPTY_BASES = frozenset(("object", "ABC", "Generic", "Protocol"))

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
    positional_only: bool = False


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
    needs: tuple[str, ...] = ()  # what its constructor requires
    unread: str | None = None  # the library base whose constructor couldn't be read


@dataclass(frozen=True)
class _Class:
    name: str
    file: str
    line: int
    bases: tuple[str, ...]
    methods: frozenset[str]
    init: tuple[str, ...] | None  # what its own `__init__` requires; None: it has none
    fields: tuple[tuple[str, bool], ...]  # annotated in the class body, and whether each is required
    is_dataclass: bool


@dataclass(frozen=True)
class _Source:
    """What one file holds."""

    classes: list[_Class]
    found: list[tuple[Candidate, _Class | None]]  # with the class that has to be built, if any
    hidden: list[str]  # notes on functions that only a hook can call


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


def _git(root: Path) -> str | None:
    """git by its absolute path, never one from the current folder or from the repo.

    Left to the system, Windows looks in the current folder first, and so does an empty entry of PATH elsewhere.
    """
    program = "git.exe" if os.name == "nt" else "git"
    inside, current = root.resolve(), Path.cwd().resolve()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        path = Path(entry.strip('"')) / program
        if not path.is_absolute() or not os.path.isfile(path) or not os.access(path, os.X_OK):
            continue
        real = path.resolve()
        if current in (path.parent.resolve(), real.parent):
            continue
        if not (path.is_relative_to(root) or real.is_relative_to(inside)):
            return str(path)
    return None


def _tracked(root: Path, notes: list[str]) -> list[str] | None:
    """What git tracks, or None when the folder has to be walked."""
    if not (root / ".git").exists():
        return None
    walked = "so the folder was walked, untracked files included"
    git = _git(root)
    if git is None:
        notes.append(f"there is no git on PATH outside the repo, {walked}")
        return None
    # fsmonitor is a program named by the repo's own config; listing files mustn't start it.
    command = [git, "-c", "core.fsmonitor=false", "-C", str(root), "ls-files", "-z", "--", "*.py"]
    try:
        listed = subprocess.run(command, capture_output=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        notes.append(f"git couldn't list the files, {walked}: {error}")
        return None
    names = [name for name in listed.stdout.decode("utf-8", "surrogateescape").split("\0") if name]
    if not names:
        notes.append(f"git tracks no Python files in {root}; `git add` them first")
    return names


def _walked(root: Path, unreadable: list[str]) -> Iterator[str]:
    def lost(error: OSError) -> None:
        unreadable.append(Path(error.filename).relative_to(root).as_posix())

    for folder, folders, files in os.walk(root, onerror=lost):
        kept = []
        for name in sorted(folders):
            if name.startswith(".") or name in UNWALKED_FOLDERS:
                continue
            path = Path(folder) / name
            try:
                if not (path / "pyvenv.cfg").exists():
                    kept.append(name)
            except OSError:
                unreadable.append(path.relative_to(root).as_posix())
        folders[:] = kept
        for name in files:
            if name.endswith(".py"):
                yield (Path(folder) / name).relative_to(root).as_posix()


def _python_files(root: Path, notes: list[str]) -> list[str]:
    names = _tracked(root, notes)
    if names is None:
        unreadable: list[str] = []
        names = list(_walked(root, unreadable))
        if unreadable:
            notes.append(f"skipped {len(unreadable)} folder(s) that can't be read: {_listing(unreadable)}")
    return sorted(
        name for name in names if not SKIPPED_FOLDERS.intersection(part.lower() for part in name.split("/")[:-1])
    )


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


# --- reading definitions --------------------------------------------------------------------------------------

_Function = ast.FunctionDef | ast.AsyncFunctionDef


def _last_name(node: ast.expr) -> str:
    """`abc.abstractmethod`, `dataclass(frozen=True)` and `Protocol[T]` by their last name."""
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Subscript):
        node = node.value
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _parameters(function: _Function, bound: bool) -> tuple[Parameter, ...]:
    """All but `*args` and `**kwargs`. `bound`: the first one is `self` or `cls`."""
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    everything = list(zip(positional, defaults, strict=True)) + list(
        zip(args.kwonlyargs, args.kw_defaults, strict=True)
    )
    return tuple(
        Parameter(
            arg.arg,
            None if arg.annotation is None else ast.unparse(arg.annotation),
            None if default is None else ast.unparse(default),
            index < len(args.posonlyargs),
        )
        for index, (arg, default) in enumerate(everything)
    )[1 if bound else 0 :]


def _required_by(init: ast.FunctionDef) -> tuple[str, ...]:
    args = init.args
    positional = [*args.posonlyargs, *args.args][1:]
    required = positional[: max(len(positional) - len(args.defaults), 0)]
    required += [arg for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True) if default is None]
    return tuple(arg.arg for arg in required)


def _is_required(value: ast.expr | None) -> bool:
    """Whether a field with this right-hand side has to be given: none, `...`, or `Field()` without a default."""
    if value is None or isinstance(value, ast.Constant) and value.value is Ellipsis:
        return True
    if not isinstance(value, ast.Call) or _last_name(value) not in ("Field", "field"):
        return False
    given = {word.arg: word.value for word in value.keywords}
    init = given.get("init")
    if "default_factory" in given or isinstance(init, ast.Constant) and not init.value:
        return False
    default = given.get("default", value.args[0] if value.args else None)
    return default is None or _is_required(default)


def _is_class_variable(annotation: ast.expr) -> bool:
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        return annotation.value.partition("[")[0].strip().rpartition(".")[2] == "ClassVar"
    return _last_name(annotation) == "ClassVar"


def _class(node: ast.ClassDef, file: str) -> _Class:
    functions = [item for item in node.body if isinstance(item, _Function)]
    init = next((f for f in functions if f.name == "__init__" and isinstance(f, ast.FunctionDef)), None)
    fields = tuple(
        (item.target.id, _is_required(item.value))
        for item in node.body
        if isinstance(item, ast.AnnAssign)
        and isinstance(item.target, ast.Name)
        and not _is_class_variable(item.annotation)
    )
    return _Class(
        node.name,
        file,
        node.lineno,
        tuple(_last_name(base) for base in node.bases),
        frozenset(function.name for function in functions),
        None if init is None else _required_by(init),
        fields,
        any(_last_name(decorator) == "dataclass" for decorator in node.decorator_list),
    )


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


def _read(path: Path, file: str, module: str) -> _Source:
    """Everything that is taken from one file's text, so that one guard covers all of it."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(path.read_bytes(), filename=file)
    classes = {node.name: _class(node, file) for node in tree.body if isinstance(node, ast.ClassDef)}
    source = _Source(list(classes.values()), [], [])
    for call, function, owner, bound in _definitions(tree, module):
        for kind in _kinds(function.name):
            params = _parameters(function, bound)
            named = tuple(param for param in params if not param.positional_only)
            given = _inputs(kind, named)
            if given is None:
                if _inputs(kind, params) is not None:
                    source.hidden.append(
                        f"{file}:{function.lineno}: {call} takes an input by position only, so it needs a hook"
                    )
                continue
            class_name = owner.name if owner else None
            candidate = Candidate(kind, call, file, function.lineno, function.name, class_name, given, named)
            built = classes[owner.name] if owner and f"{owner.name}()" in call else None
            source.found.append((candidate, built))
    return source


def _sources(root: Path, notes: list[str]) -> Iterator[_Source]:
    """What every readable file holds; the others are counted in `notes`."""
    unnameable: list[str] = []
    irregular: list[str] = []
    large: list[str] = []
    broken: list[str] = []
    for file in _python_files(root, notes):
        module = _module(file)
        if module is None:
            unnameable.append(file)
            continue
        try:
            path = root / file
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):  # opening a pipe or a device may never return
                irregular.append(file)
                continue
            if info.st_size > MAX_BYTES:
                large.append(file)
                continue
            source = _read(path, file, module)
        except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
            broken.append(file)
            continue
        yield source
    for files, why in (
        (unnameable, "whose path can't be imported by name (load them in a hook)"),
        (irregular, "that aren't regular files"),
        (large, "over 1 MB"),
        (broken, "that couldn't be read, have a syntax error or are nested too deep"),
    ):
        if files:
            notes.append(f"skipped {len(files)} file(s) {why}: {_listing(files)}")


def _constructor(built: _Class, classes: dict[str, list[_Class]]) -> tuple[tuple[str, ...], str | None]:
    """What `Class()` lacks, and the library base that may hold a constructor nobody here could read.

    Bases are followed by name among the scanned classes, one in the same file before any other.
    """
    lineage: list[_Class] = []
    libraries: list[str] = []
    waiting = [built]
    while waiting:  # depth first, left to right
        current = waiting.pop(0)
        lineage.append(current)
        bases = []
        for name in current.bases:
            others = [c for c in classes.get(name, ()) if c is not current]
            found = next((c for c in others if c.file == current.file), others[0] if others else None)
            if found is None or found in lineage:
                libraries.append(name)
            else:
                bases.append(found)
        waiting = bases + waiting

    model = "BaseModel" in libraries  # pydantic writes the constructor from the fields
    unread = next((name for name in libraries if name not in EMPTY_BASES and name != "BaseModel"), None)
    for current in lineage:
        if current.init is not None:
            return current.init, None
        if current.is_dataclass or model:
            fields: dict[str, bool] = {}
            for ancestor in reversed(lineage):
                if ancestor.is_dataclass or model:
                    fields.update(ancestor.fields)
            needs = tuple(name for name, required in fields.items() if required and not (model and name[0] == "_"))
            return needs, unread
    return (), unread


def _inherited(classes: list[_Class], candidates: dict[StageKind, list[Candidate]]) -> Iterator[str]:
    """Methods a class only gets from a base: said, not followed."""
    defined = {found.name for found in classes}
    for found in classes:
        for base in found.bases:
            for kind in KINDS:
                theirs = sorted({c.function for c in candidates[kind] if c.class_name == base} - found.methods)
                if theirs:
                    yield (
                        f"{found.file}:{found.line}: {found.name} inherits {', '.join(theirs)} from {base}; "
                        "an inherited method isn't drafted"
                    )
                word = WORDS[kind]
                # A base from a library, named for the kind, as its class is.
                if base not in defined and word in base and word in found.name:
                    if not any(c.class_name == found.name for c in candidates[kind]):
                        yield (
                            f"{found.file}:{found.line}: {found.name} has no {kind} method of its own; "
                            f"what it inherits from {base} isn't followed"
                        )


def _candidates(root: Path, notes: list[str]) -> dict[StageKind, list[Candidate]]:
    sources = list(_sources(root, notes))
    classes: dict[str, list[_Class]] = {}
    for source in sources:
        for found in source.classes:
            classes.setdefault(found.name, []).append(found)
    by_call: dict[tuple[StageKind, str], Candidate] = {}
    for source in sources:
        notes += source.hidden
        for candidate, built in source.found:
            if built:
                needs, unread = _constructor(built, classes)
                candidate = replace(candidate, needs=needs, unread=unread)
            by_call[candidate.kind, candidate.call] = candidate
    ranked = {kind: sorted((c for (of, _), c in by_call.items() if of == kind), key=_rank) for kind in KINDS}
    notes += _inherited([found for source in sources for found in source.classes], ranked)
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
    if best.unread:
        why = f"{best.class_name}() may need arguments: its constructor is in {best.unread} and couldn't be read"
        lines.append(_comment(why))
        notes.append(f"{kind}: {best.call}: {why}")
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
        return None if os.path.isfile(venv) else f"there is no {venv}; pass --python with the target's interpreter"
    return None if os.path.isfile(python) else f"no such file: {python}; pass --python with the target's interpreter"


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
