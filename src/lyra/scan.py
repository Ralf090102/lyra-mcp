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
RUNNERS_UP = 3  # shown with what is guessed about them
LISTED = 50  # shown at all
# How far up a class's bases are followed. Real chains are short, and each class walks its own.
MAX_BASES = 50
# Bases that put nothing into a constructor.
EMPTY_BASES = frozenset(("object", "ABC", "Generic", "Protocol"))
# Class decorators that leave the constructor as the class body shows it.
KNOWN_DECORATORS = frozenset(("dataclass", "final"))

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
    unread: str | None = None  # why the source doesn't settle what the constructor takes
    abstract: tuple[str, ...] = ()  # abstract methods that seem to be left unwritten


@dataclass(frozen=True)
class _Class:
    name: str
    module: str
    file: str
    line: int
    bases: tuple[str, ...]  # dotted, as written; "" for one made in code
    methods: frozenset[str]
    doubt: str | None  # why its body can't be taken for what its constructor is
    init: tuple[str, ...] | None  # what its own `__init__` requires; None: it has none
    fields: tuple[tuple[str, bool, bool, bool], ...]  # name, required in a dataclass, in a model, bare
    written: frozenset[str]  # every name the body gives a value
    abstract: frozenset[str]  # those it declares abstract
    is_dataclass: bool
    generates: bool  # a dataclass that writes `__init__`


@dataclass(frozen=True)
class _Module:
    classes: dict[str, _Class]
    bound: dict[str, list[tuple[int, str, str]]]  # name -> (line, "class", "import" or "made", what was imported)


@dataclass(frozen=True)
class _Source:
    """What one file holds."""

    name: str
    module: _Module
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
    ("has no abstract method left, so it can be built", lambda c: not c.abstract),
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


def _annotated_default(annotation: ast.expr) -> bool:
    """`Annotated[int, Field(default=5)]`: pydantic reads the default from there."""
    if not (isinstance(annotation, ast.Subscript) and _last_name(annotation) == "Annotated"):
        return False
    extra = annotation.slice.elts[1:] if isinstance(annotation.slice, ast.Tuple) else []
    return any(isinstance(item, ast.Call) and _last_name(item) == "Field" and not _is_required(item) for item in extra)


def _is_field(annotation: ast.expr) -> bool:
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        name = annotation.value.partition("[")[0].strip().rpartition(".")[2]
    else:
        name = _last_name(annotation)
    return name not in ("ClassVar", "KW_ONLY")


def _dotted(node: ast.expr) -> str:
    """`pkg.mod.Base[int]` as `pkg.mod.Base`; "" for anything that isn't a name."""
    if isinstance(node, ast.Subscript):
        node = node.value
    if isinstance(node, ast.Attribute):
        inner = _dotted(node.value)
        return f"{inner}.{node.attr}" if inner else ""
    return node.id if isinstance(node, ast.Name) else ""


def _is_false_on_import(test: ast.expr) -> bool:
    """`if TYPE_CHECKING:` and `if __name__ == "__main__":`"""
    if isinstance(test, ast.Compare):
        return ast.unparse(test) in ("__name__ == '__main__'", "'__main__' == __name__")
    return _last_name(test) == "TYPE_CHECKING"


def _statements(body: list[ast.stmt], top: bool = True) -> Iterator[tuple[ast.stmt, bool]]:
    """Every statement that runs with this body, and whether it always does: `if`, `try` and the like don't."""
    for node in body:
        yield node, top
        if not isinstance(node, _Function | ast.ClassDef):
            not_imported = isinstance(node, ast.If) and _is_false_on_import(node.test)
            for inner in ("orelse",) if not_imported else ("body", "orelse", "finalbody"):
                yield from _statements(getattr(node, inner, []), False)
            for part in (*getattr(node, "handlers", ()), *getattr(node, "cases", ())):
                yield from _statements(part.body, False)


def _targets(node: ast.stmt) -> list[ast.expr]:
    if isinstance(node, ast.Assign):
        return node.targets
    if isinstance(node, ast.AugAssign) or isinstance(node, ast.AnnAssign) and node.value is not None:
        return [node.target]
    return []


def _doubt(node: ast.ClassDef) -> str | None:
    """What in the class itself keeps the source from saying how it is built."""
    if any(word.arg == "metaclass" and _last_name(word.value) != "ABCMeta" for word in node.keywords):
        return "it has a metaclass"
    for decorator in node.decorator_list:
        if _last_name(decorator) not in KNOWN_DECORATORS:
            return f"it is decorated with {_last_name(decorator) or 'an expression'}"
        if isinstance(decorator, ast.Call):
            for word in decorator.keywords:
                if word.arg == "init" and not isinstance(word.value, ast.Constant):
                    return "whether dataclass writes its `__init__` depends on a value"
    for item, always in _statements(node.body):
        if isinstance(item, _Function) and item.name == "__new__":
            return "it defines `__new__`"
        if isinstance(item, _Function) and item.name == "__init__" and not always:
            return "its `__init__` is defined under a condition"
        if any(isinstance(target, ast.Name) and target.id == "__init__" for target in _targets(item)):
            return "its `__init__` is assigned in code"
    inits = [item for item in node.body if isinstance(item, ast.FunctionDef) and item.name == "__init__"]
    if not inits:
        return None
    last = inits[-1]  # with overloads, the implementation
    for decorator in last.decorator_list:
        name = _last_name(decorator)
        if name == "overload":
            return "its `__init__` has only overload stubs"
        return f"its `__init__` is decorated with {name or 'an expression'}"
    forwards = (last.args.vararg or last.args.kwarg) and not _required_by(last)
    if forwards and any(_dotted(base).rpartition(".")[2] not in EMPTY_BASES for base in node.bases):
        return "its `__init__` passes its arguments on to a base"
    return None


def _from_pydantic(decorator: ast.expr, bound: dict[str, list[tuple[int, str, str]]]) -> bool:
    """`pydantic.dataclasses.dataclass`, however it was imported."""
    head, _, rest = _dotted(decorator.func if isinstance(decorator, ast.Call) else decorator).partition(".")
    return any(
        how == "import" and f"{imported}.{rest}".startswith("pydantic.") for _, how, imported in bound.get(head, ())
    )


def _class(node: ast.ClassDef, module: str, file: str, bound: dict[str, list[tuple[int, str, str]]]) -> _Class:
    functions = [item for item in node.body if isinstance(item, _Function)]
    inits = [item for item in functions if item.name == "__init__" and isinstance(item, ast.FunctionDef)]
    decorators = [decorator for decorator in node.decorator_list if _last_name(decorator) == "dataclass"]
    pydantic = any(_from_pydantic(decorator, bound) for decorator in decorators)
    switched_off = any(
        word.arg == "init" and isinstance(word.value, ast.Constant) and not word.value.value
        for decorator in decorators
        if isinstance(decorator, ast.Call)
        for word in decorator.keywords
    )
    fields = []
    for item in node.body:
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name) and _is_field(item.annotation):
            required = _is_required(item.value)
            in_model = required and not _annotated_default(item.annotation)
            required = in_model if pydantic else required
            fields.append((item.target.id, required, in_model, required and item.value is None))
    written = {function.name for function in functions}
    for statement, _ in _statements(node.body):
        written.update(target.id for target in _targets(statement) if isinstance(target, ast.Name))
    return _Class(
        node.name,
        module,
        file,
        node.lineno,
        tuple(_dotted(base) for base in node.bases),
        frozenset(function.name for function in functions),
        _doubt(node),
        _required_by(inits[-1]) if inits else None,
        tuple(fields),
        frozenset(written),
        frozenset(
            function.name
            for function in functions
            if any(_last_name(decorator).startswith("abstract") for decorator in function.decorator_list)
        ),
        bool(decorators),
        bool(decorators) and not switched_off,
    )


def _imported_from(node: ast.ImportFrom, module: str, is_package: bool) -> str:
    """The module a `from ... import` names, with a relative one made whole."""
    if not node.level:
        return node.module or ""
    package = module.split(".") if is_package else module.split(".")[:-1]
    package = package[: max(len(package) - node.level + 1, 0)]
    return ".".join([*package, *([node.module] if node.module else [])])


def _bindings(tree: ast.Module, module: str, is_package: bool) -> dict[str, list[tuple[int, str, str]]]:
    """Every way the file gives a name its value, or changes how a class is built."""
    bound: dict[str, list[tuple[int, str, str]]] = {}

    def bind(name: str, line: int, how: str, imported: str = "") -> None:
        bound.setdefault(name, []).append((line, how, imported))

    for node, always in _statements(tree.body):
        if isinstance(node, ast.ClassDef):
            bind(node.name, node.lineno, "class" if always else "made")
        elif isinstance(node, _Function):
            bind(node.name, node.lineno, "made")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                first = alias.name.partition(".")[0]
                bind(alias.asname or first, node.lineno, "import", alias.name if alias.asname else first)
        elif isinstance(node, ast.ImportFrom):
            source = _imported_from(node, module, is_package)
            for alias in node.names:
                imported = f"{source}.{alias.name}" if source else alias.name
                bind(alias.asname or alias.name, node.lineno, "import", imported)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and _dotted(node.value.func) == "setattr":
            if node.value.args and isinstance(node.value.args[0], ast.Name):
                bind(node.value.args[0].id, node.lineno, "made")
        for target in _targets(node):
            if isinstance(target, ast.Attribute) and target.attr in ("__init__", "__new__", "__signature__"):
                if isinstance(target.value, ast.Name):
                    bind(target.value.id, node.lineno, "made")
            for name in ast.walk(target):
                if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store):
                    bind(name.id, node.lineno, "made")
    return bound


def _definitions(tree: ast.Module, module: str) -> Iterator[tuple[str, _Function, ast.ClassDef | None, bool]]:
    """(call, function, class, is a method of an instance) for every public function and method."""
    for node, _ in _statements(tree.body):
        if isinstance(node, _Function) and not node.name.startswith("_"):
            yield f"{module}:{node.name}", node, None, False
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            if "Protocol" in map(_last_name, node.bases):
                continue
            for item, _ in _statements(node.body):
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
    bindings = _bindings(tree, module, file.endswith("__init__.py"))
    classes = {
        n.name: _class(n, module, file, bindings) for n, _ in _statements(tree.body) if isinstance(n, ast.ClassDef)
    }
    for name, found in classes.items():
        if any(line > found.line for line, _, _ in bindings[name]):
            classes[name] = replace(found, doubt="it is replaced or changed in code further down")
    source = _Source(module, _Module(classes, bindings), [], [])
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


class _Unsure(Exception):
    """The source doesn't say which class is meant."""


def _resolve(
    dotted: str,
    module: str,
    modules: dict[str, _Module],
    before: int | None = None,
    seen: frozenset[tuple[str, str]] = frozenset(),
) -> _Class | str:
    """The class a base refers to, as that module binds the name; a string for one outside the scanned files."""
    head, _, rest = dotted.partition(".")
    bindings = modules[module].bound.get(head, ())
    bound = {(how, imported) for line, how, imported in bindings if before is None or line < before}
    if not bound:
        if head in EMPTY_BASES:
            return dotted
        raise _Unsure(f"{dotted or 'a base'} isn't defined or imported there by name")
    if len(bound) > 1:
        raise _Unsure(f"{head} is bound more than once")
    how, imported = bound.pop()
    if how == "class" and not rest:
        return modules[module].classes[head]
    if how != "import":
        raise _Unsure(f"{dotted} is made or changed in code")
    full = f"{imported}.{rest}" if rest else imported
    where, _, name = full.rpartition(".")
    if where not in modules or (where, name) in seen or len(seen) > MAX_BASES:
        return full
    return _resolve(name, where, modules, seen=seen | {(where, name)})


def _lineage(built: _Class, modules: dict[str, _Module]) -> tuple[list[_Class], bool, str | None]:
    """The class and its bases while there is exactly one; whether a pydantic model ends it; why it stops short."""
    chain = [built]
    while True:
        current = chain[-1]
        try:
            bases = [_resolve(base, current.module, modules, current.line) for base in current.bases]
        except _Unsure as why:
            return chain, False, str(why)
        real = [base for base in bases if not (isinstance(base, str) and base.rpartition(".")[2] in EMPTY_BASES)]
        if not real:
            return chain, False, None
        if len(real) > 1:
            return chain, False, "it has more than one base class"
        base = real[0]
        if len(chain) > MAX_BASES:
            return chain, False, "it has too many bases above it to follow"
        if isinstance(base, str):
            if base.startswith("pydantic.") and base.endswith(".BaseModel"):
                return chain, True, None
            return chain, False, f"its base {base} doesn't match a module path from the root"
        if base in chain:
            return chain, False, "its bases go in a circle"
        chain.append(base)


def _constructor(built: _Class, modules: dict[str, _Module]) -> tuple[tuple[str, ...], str | None]:
    """What `Class()` lacks; or nothing, and why the source doesn't settle it. Nothing is guessed."""
    chain, model, stopped = _lineage(built, modules)
    for depth, current in enumerate(chain):
        if current.doubt:
            return (), current.doubt
        if current.init is not None:
            return current.init, None
        if current.generates or model:  # the constructor is written from the fields of the whole chain
            above = chain[depth:]
            reason = stopped or next((ancestor.doubt for ancestor in above if ancestor.doubt), None)
            if reason:
                return (), reason
            fields: dict[str, bool] = {}
            for ancestor in reversed(above):
                if ancestor.is_dataclass or model:
                    for name, in_dataclass, in_model, bare in ancestor.fields:
                        if model:
                            fields[name] = in_model
                        elif not (bare and name in fields):  # the inherited class attribute is its default
                            fields[name] = in_dataclass
            needs = tuple(name for name, required in fields.items() if required and not (model and name[0] == "_"))
            return needs, None
    return (), stopped


def _follow(dotted: str, current: _Class, modules: dict[str, _Module]) -> _Class | str | None:
    """`_resolve` for one of a class's bases; None when the source doesn't say which it is."""
    try:
        return _resolve(dotted, current.module, modules, current.line)
    except _Unsure:
        return None


def _left_abstract(built: _Class, modules: dict[str, _Module]) -> tuple[str, ...]:
    """Abstract methods that no class reached from this one writes. Bases that can't be followed are left out."""
    family = [built]
    for current in family:  # grows while it is walked
        if len(family) > MAX_BASES:
            break
        for dotted in current.bases:
            base = _follow(dotted, current, modules)
            if isinstance(base, _Class) and base not in family:
                family.append(base)
    declared = set().union(*(found.abstract for found in family))
    written = set().union(*(found.written - found.abstract for found in family))
    return tuple(sorted(declared - written))


def _inherited(modules: dict[str, _Module], candidates: dict[StageKind, list[Candidate]]) -> Iterator[str]:
    """Methods a class only gets from a base: said, not followed."""
    classes = [found for module in modules.values() for found in module.classes.values()]
    defined = {found.name for found in classes}
    drafted: dict[tuple[StageKind, str, str | None], set[str]] = {}
    for kind, ranked in candidates.items():
        for candidate in ranked:
            drafted.setdefault((kind, candidate.file, candidate.class_name), set()).add(candidate.function)
    for found in classes:
        where = f"{found.file}:{found.line}: {found.name}"
        for dotted in found.bases:
            base = _follow(dotted, found, modules)
            for kind in KINDS:
                if isinstance(base, _Class):
                    theirs = sorted(drafted.get((kind, base.file, base.name), set()) - found.methods)
                    if theirs:
                        yield f"{where} inherits {', '.join(theirs)} from {base.name}; an inherited method isn't drafted"
                    continue
                name = (base or dotted).rpartition(".")[2]
                word = WORDS[kind]
                # A base from a library, named for the kind, as its class is.
                if (base or name not in defined) and word in name and word in found.name:
                    if (kind, found.file, found.name) not in drafted:
                        yield f"{where} has no {kind} method of its own; what it inherits from {name} isn't followed"


def _candidates(root: Path, notes: list[str]) -> dict[StageKind, list[Candidate]]:
    sources = list(_sources(root, notes))
    modules = {source.name: source.module for source in sources}
    by_call: dict[tuple[StageKind, str], Candidate] = {}
    for source in sources:
        notes += source.hidden
        for candidate, built in source.found:
            if built:
                needs, unread = _constructor(built, modules)
                left = _left_abstract(built, modules)
                candidate = replace(candidate, needs=needs, unread=unread, abstract=left)
            by_call[candidate.kind, candidate.call] = candidate
    ranked = {kind: sorted((c for (of, _), c in by_call.items() if of == kind), key=_rank) for kind in KINDS}
    notes += _inherited(modules, ranked)
    return ranked


# --- writing --------------------------------------------------------------------------------------------------


def _toml(text: str) -> str:
    """A TOML basic string."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + re.sub(r"[\x00-\x1f\x7f]", lambda match: f"\\u{ord(match[0]):04x}", escaped) + '"'


def _utf8(text: str) -> str:
    """A lone surrogate, which source text can spell but no file can hold, becomes U+FFFD."""
    return re.sub(r"[\ud800-\udfff]", "\ufffd", text)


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
    built = f"{best.class_name}()"
    if best.unread:
        why = (
            f"{built} may need arguments: its constructor couldn't be read, since {best.unread}; `lyra check` will tell"
        )
        lines.append(_comment(why))
        notes.append(f"{kind}: {best.call}: {why}")
    blockers = []
    if best.abstract:
        left = ", ".join(best.abstract)
        blockers.append(f"{built} seems to have abstract methods left ({left}), so this likely takes a hook")
    if best.needs:
        blockers.append(f"{built} seems to need {', '.join(best.needs)}, so this likely takes a hook")
    for blocker in blockers:
        why = f"{blocker}; `lyra check` is the test"
        lines.append(_comment(why))
        notes.append(f"{kind}: {best.call} ({best.file}:{best.line}) is commented out: {why}")
    if blockers:
        stage = [_comment(line.removeprefix("# ")) for line in stage]
    lines += stage
    for other in rest[:RUNNERS_UP]:
        guesses = []
        if other.abstract:
            guesses.append("seems to have abstract methods left")
        if other.needs:
            guesses.append(f"seems to need {', '.join(other.needs)} to be built")
        guess = f", {' and '.join(guesses)}; `lyra check` is the test" if guesses else ""
        lines.append(_comment(f"also possible: {other.call} ({other.file}:{other.line}){guess}"))
    # The order is a guess too, so what ranks low isn't left out.
    lines += [_comment(f"further down: {low.call} ({low.file}:{low.line})") for low in rest[RUNNERS_UP:LISTED]]
    if len(rest) > LISTED:
        lines.append(_comment(f"and {len(rest) - LISTED} more"))
    return lines, not blockers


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
    return Draft(_utf8("\n".join(lines) + "\n"), [_utf8(note) for note in notes], candidates)
