"""WiQAS's generator needs a config and returns its errors as text; its scorer is a script in a folder that no import
can name. Both need Ollama with the model named here, and the scorer also `nomic-embed-text`."""

import sys
from functools import lru_cache
from pathlib import Path

from src.generation.generator import WiQASGenerator
from src.utilities.config import WiQASConfig

MODEL = "mistral:latest"


@lru_cache(maxsize=None)
def generator():
    built = WiQASGenerator(WiQASConfig())
    built.retriever._initialize_components()  # else its reranker comes with the first query
    return built


def reranker():
    return generator().retriever._reranker


def generate(query, k=5, model=MODEL):
    built = generator()
    built.answer_config.model = model
    result = built.generate(query, k=k, show_contexts=True)
    if result["answer"].startswith("[Error:"):
        raise RuntimeError(result["answer"])
    return result


def evaluate(answer, reference, query="", documents=(), model=MODEL):
    sys.path.append(str(Path("src/evaluation/[3] ragas").resolve()))
    import ragas_fixed

    item = ragas_fixed.EvaluationInput(query, reference, answer, [document["content"] for document in documents or ()])
    try:
        judges = ragas_fixed.setup_ollama_for_ragas(model)
    except SystemExit:
        raise RuntimeError(f"no answer from Ollama with {model} and nomic-embed-text") from None
    [result] = ragas_fixed.evaluate_with_ragas([item], *judges, model)
    return {"answer_similarity": result.answer_similarity}
