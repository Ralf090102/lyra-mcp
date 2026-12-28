"""From the text of a stage's `call` to a function, and what that function takes.

Runs inside targets: standard library only, Python 3.9 or newer, no import from Lyra.
"""

from __future__ import annotations

import functools
import inspect
import re
import sys
from typing import Any, Callable, Optional

DOC_CHARS = 1500  # of a docstring; the rest is cut
_REST = (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)  # *args and **kwargs


def _takes_extra(signature: inspect.Signature) -> bool:
    return any(p.kind is p.VAR_KEYWORD for p in signature.parameters.values())


def walk(module: Any, call: str, kept: dict[str, Any], enter: Callable[[str], None]) -> Callable[..., Any]:
    """The function `call` names inside its imported module.

    What a `()` built is put in `kept` under the text up to there, so stages can share it. `enter` is told the phase
    that starts, so an error can be blamed on the right one.
    """
    enter("resolve")
    done, _, path = call.partition(":")
    value, between = module, ":"
    for part in path.split("."):
        done, between = done + between + part, "."
        if not part.endswith("()"):
            value = getattr(value, part)
            continue
        if done not in kept:
            build = _callable(getattr(value, part[:-2]), done)
            enter("construct")
            kept[done] = build()
            enter("resolve")
        value = kept[done]
    return _callable(value, call)


def _callable(value: Any, text: str) -> Callable[..., Any]:
    if not callable(value):
        raise TypeError(f"{text.removesuffix('()')} can't be called: it is a {type(value).__name__}")
    return value


def signature(function: Callable[..., Any], stage: dict[str, Any]) -> inspect.Signature:
    try:
        if sys.version_info >= (3, 14):
            from annotationlib import Format

            # Annotations aren't evaluated until asked for, and may name what is imported for type checkers only.
            found = inspect.signature(function, annotation_format=Format.STRING)
        else:
            found = inspect.signature(function)
    except (TypeError, ValueError) as problem:
        raise TypeError(f"{stage['call']} doesn't tell its parameters; write a hook that calls it") from problem
    for name in stage["input"].values():
        if name in found.parameters and found.parameters[name].kind is inspect.Parameter.POSITIONAL_ONLY:
            raise TypeError(f"{stage['call']} takes {name!r} by position only; write a hook that calls it")
    return found


def docstring(function: Callable[..., Any]) -> Optional[str]:
    """What the target says about the function. None if that is nothing, or can't be read."""
    try:
        while isinstance(function, functools.partial):
            function = function.func
        if not (
            inspect.isroutine(function) or inspect.isclass(function) or "__doc__" in getattr(function, "__dict__", ())
        ):
            function = type(function).__call__  # an object's own text is that of its class, not about a call
        text = inspect.cleandoc(function.__doc__).strip() if isinstance(function.__doc__, str) else ""
    except Exception:  # noqa: BLE001 - target code can do anything
        return None
    return text[:DOC_CHARS] + "\u2026" if len(text) > DOC_CHARS else text or None


def misfit(signature: inspect.Signature, arguments: dict[str, Any]) -> Optional[str]:
    """Every way in which the arguments don't fit, where `bind` stops at the first."""
    try:
        signature.bind(**arguments)
    except TypeError as problem:
        own = {p.name: p for p in signature.parameters.values() if p.kind not in _REST}
        unknown = [] if _takes_extra(signature) else [name for name in arguments if name not in own]
        missing = [name for name, p in own.items() if p.default is p.empty and name not in arguments]
        said = [f"has no parameter {_list(unknown)}"] if unknown else []
        said += [f"needs {_list(missing)}"] if missing else []
        return " and ".join(said) or str(problem)
    return None


def _list(names: list[str]) -> str:
    return ", ".join(map(repr, names))


def _type(annotation: Any) -> Optional[str]:
    if annotation is inspect.Parameter.empty:
        return None
    text = annotation if isinstance(annotation, str) else inspect.formatannotation(annotation)
    return re.sub(r" at 0x[0-9A-Fa-f]+", "", text)  # an address differs in each process, and would look like a change


def describe(signature: inspect.Signature, given: dict[str, str]) -> dict[str, Any]:
    """The parameters, with the canonical inputs that `given` maps onto them."""
    bound = {parameter: canonical for canonical, parameter in given.items()}
    return {
        "params": [
            {
                "name": p.name,
                "type": _type(p.annotation),
                "required": p.default is p.empty,
                "default": None if p.default is p.empty else p.default,
                "bound_to": bound.get(p.name),
            }
            for p in signature.parameters.values()
            if p.kind not in _REST and p.name != "self"
        ],
        "accepts_extra": _takes_extra(signature),
    }
