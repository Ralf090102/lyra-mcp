"""From the text of a stage's `call` to a function, and what that function takes.

Runs inside targets: standard library only, Python 3.9 or newer, no import from Lyra.
"""

from __future__ import annotations

import inspect
from typing import Any, Callable, Optional


def walk(module: Any, call: str) -> Callable[..., Any]:
    """The function `call` names inside its imported module."""
    value = module
    for part in call.partition(":")[2].split("."):
        value = getattr(value, part[:-2])() if part.endswith("()") else getattr(value, part)
    return value


def _type(annotation: Any) -> Optional[str]:
    if annotation is inspect.Parameter.empty:
        return None
    return annotation if isinstance(annotation, str) else inspect.formatannotation(annotation)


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
        ],
        "accepts_extra": False,
    }
