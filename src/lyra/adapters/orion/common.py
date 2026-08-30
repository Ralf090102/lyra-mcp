"""Shared types and machine-specific defaults for Orion-backed stages."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class OrionSearchResultModel(BaseModel):
    """Mirrors Orion's own SearchResult.to_dict() shape exactly.

    Deliberately a separate model from adapters.wiqas.common.SearchResultModel,
    not shared, even though today's wire shape is identical
    (id/content/metadata/score/search_type). These are two independent
    external contracts — Orion's own to_dict(), WiQAS's own to_dict() —
    that happen to match today; sharing one model would couple them, so a
    future change to either project's own output shape doesn't silently
    break the other's adapter.

    Confirmed by reading Orion's actual source (src/retrieval/search.py),
    not just its documented signatures:
      - SearchResult.to_dict() serializes the `document_id` attribute
        under the JSON key "id" — hence the alias below, same pattern as
        WiQAS.
      - RerankerManager.rerank_search_results() (src/retrieval/
        reranker.py) reads/returns dicts keyed on "id" too, and its
        output also omits `search_type` — same shape as WiQAS's reranker.
      - SearchResult also carries an `embedding: list[float] | None`
        attribute, but to_dict() deliberately excludes it — not modeled
        here, since it never appears on the wire.
    """

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    document_id: str = Field(alias="id")
    content: str
    metadata: dict
    score: float
    search_type: str | None = None


def default_orion_repo_root() -> Path:
    """Orion repo root, from ORION_REPO_ROOT or a hardcoded machine default."""
    return Path(os.environ.get("ORION_REPO_ROOT", r"D:\GitHub\Orion"))


def default_orion_venv_python() -> Path:
    """Orion's own venv python, from ORION_VENV_PYTHON or derived from the repo root.

    Orion's internal code (`from src.retrieval... import ...`) only imports
    cleanly inside this venv, since that's where its ML deps (chromadb,
    sentence-transformers, fastapi) are installed.
    """
    env = os.environ.get("ORION_VENV_PYTHON")
    if env:
        return Path(env)
    return default_orion_repo_root() / ".venv" / "Scripts" / "python.exe"


class OrionStageConfigMixin(BaseModel):
    """Shared machine-specific knobs for any Orion-backed stage config."""

    # Fallback only — concrete configs override this with their own
    # confirmed-live value, same convention as WiQASStageConfigMixin.
    timeout_s: float = 60.0
