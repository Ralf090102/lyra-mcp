"""Shared types and machine-specific defaults for WiQAS-backed stages."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class SearchResultModel(BaseModel):
    """Mirrors WiQAS's SearchResult.to_dict() shape exactly.

    This is the wire format both the retrieval stage's output and the
    rerank stage's input agree on — WiQAS's RerankerManager.rerank_search_
    results() takes and returns dicts in (almost) this shape, which is
    what lets a pipeline graph wire retrieval's output directly into
    reranking's input with no translation step.

    Two real mismatches confirmed by reading WiQAS's actual source (not
    just its documented signatures), both accounted for here:
      - SearchResult.to_dict() (src/retrieval/search.py) serializes the
        `document_id` attribute under the JSON key "id", not
        "document_id" — hence the alias below.
      - RerankerManager.rerank_search_results() (src/retrieval/
        reranker.py) reads `result.get("id", ...)` on input but its
        *output* dicts omit `search_type` entirely (only
        id/content/metadata/score) — hence that field is optional here,
        not required.
    """

    model_config = ConfigDict(extra="allow", populate_by_name=True)  # tolerate WiQAS adding fields later

    document_id: str = Field(alias="id")
    content: str
    metadata: dict
    score: float
    search_type: str | None = None


def default_wiqas_repo_root() -> Path:
    """WiQAS repo root, from WIQAS_REPO_ROOT or a hardcoded machine default."""
    return Path(os.environ.get("WIQAS_REPO_ROOT", r"D:\GitHub\WiQAS"))


def default_wiqas_venv_python() -> Path:
    """WiQAS's own venv python, from WIQAS_VENV_PYTHON or derived from the repo root.

    WiQAS's internal code (`from src.retrieval... import ...`) only imports
    cleanly inside this venv, since that's where its heavy ML deps (torch,
    chromadb, sentence-transformers) are installed.
    """
    env = os.environ.get("WIQAS_VENV_PYTHON")
    if env:
        return Path(env)
    return default_wiqas_repo_root() / ".venv" / "Scripts" / "python.exe"


class WiQASStageConfigMixin(BaseModel):
    """Shared machine-specific knobs for any WiQAS-backed stage config.

    Deliberately not hardcoded into individual stage configs — these are
    absolute, machine-specific paths and must stay overridable (env vars
    today; a future per-graph override is also possible since these are
    plain config fields, not constants).
    """

    # Fallback only — both current WiQAS-backed configs (retrieval: 300s,
    # reranking: 180s) override this with their own confirmed-live value.
    # Kept as a sane default for a hypothetical future WiQAS stage that
    # doesn't override it, not because 120s has been validated for anything.
    timeout_s: float = 120.0
