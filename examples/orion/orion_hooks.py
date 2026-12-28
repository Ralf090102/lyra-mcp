"""Orion's generator needs a config, and where it fails it answers with an apology instead of an error.

Its reranker takes a cutoff from the config only, and none below 0.
"""

from functools import lru_cache

from src.generation.generate import AnswerGenerator
from src.retrieval.reranker import RerankerManager
from src.utilities.utils import ensure_config


@lru_cache(maxsize=None)
def generator():
    built = AnswerGenerator(ensure_config())
    return built, built.config.rag.llm.model


def generate(query, k=None, model=None, temperature=None, max_tokens=None):
    built, usual_model = generator()
    built.config.rag.llm.model = model or usual_model
    result = built.generate_rag_response(query, k=k, temperature=temperature, max_tokens=max_tokens)
    if result.metadata.get("error"):
        raise RuntimeError(result.answer)
    return result


@lru_cache(maxsize=None)
def reranker():
    return RerankerManager()


def rerank_with_cutoff(query, search_results, top_k=None, cutoff=0.0):
    """Orion's reranker with any cutoff. Its scores are logits, so a right passage can have one below 0."""
    reranker().reranker_config.score_threshold = cutoff
    return reranker().rerank_search_results(query, search_results, top_k)
