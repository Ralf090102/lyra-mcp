"""A generator whose constructor needs a config, and an evaluator that needs a reference."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from toy.search import count, words


@dataclass
class Config:
    model: str = "toy-1"


@dataclass
class Generation:
    answer: str
    sources: list[dict[str, Any]] = field(default_factory=list)
    model: str = ""


class Generator:
    def __init__(self, config: Config) -> None:
        count("build generator")
        self.config = config

    def generate(self, question: str, passages: list[str], style: str = "plain") -> Generation:
        count("generate")
        if self.config.model != "toy-1":
            raise RuntimeError(f"model {self.config.model!r} is not installed")
        answer = passages[0] if passages else "I don't know."
        previews = [{"index": n, "text": text[:20] + "...", "score": 0.5} for n, text in enumerate(passages)]
        return Generation(answer.upper() if style == "loud" else answer, previews, self.config.model)


def evaluate(answer: str, reference: str, contexts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Word overlap with the reference, and how many characters of context were seen."""
    count("evaluate")
    wanted = words(reference)
    seen = sum(len(context["content"]) for context in contexts or [])
    return {"overlap": len(wanted & words(answer)) / max(len(wanted), 1), "context_chars": seen, "judge": "toy"}
