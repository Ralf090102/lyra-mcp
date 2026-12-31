"""Orion's reranker and its generator, where Lyra can't call them as they are.

The reranker takes its cutoff from Orion's config only. The generator searches by itself, answers with an apology where
it fails, and what the model was given stands nowhere but in the message to it.
"""

from functools import lru_cache

from src.generation.generate import AnswerGenerator
from src.retrieval.reranker import RerankerManager
from src.retrieval.search import SearchResult
from src.utilities.config import TimingBreakdown
from src.utilities.utils import ensure_config

# What Orion writes before the passages, for its chat page and for /api/ask.
HEADERS = {"chat": "Relevant information from knowledge base:\n", "api": "Context:\n"}
SAY_SO = (
    "\n\nMOST IMPORTANT: Every fact in your answer must come from the user's documents. If they don't hold what was "
    "asked, say so in one sentence and stop there: add no facts, numbers, names or steps of your own."
)


@lru_cache(maxsize=None)
def reranker():
    return RerankerManager()


def rerank(query, search_results, top_k=None, cutoff=-3.0):
    """Orion's reranker with any cutoff. Its scores are logits, so a right passage can have one below 0."""
    reranker().reranker_config.score_threshold = cutoff
    return reranker().rerank_search_results(query, search_results, top_k)


class Found:
    """In the place of Orion's search: it finds the documents that Lyra passes in."""

    documents = ()

    def query(self, query_text, **settings):
        found = [
            SearchResult(one["id"], one["content"], one["metadata"], one["score"], "given_reranked")
            for one in self.documents
        ]
        return found, TimingBreakdown()


class Model:
    """Orion's own model client, which also remembers the message with the passages."""

    def __init__(self, client):
        self.client, self.more, self.message = client, "", None

    def generate(self, messages, **settings):
        messages = [messages[0] | {"content": messages[0]["content"] + self.more}, *messages[1:]]
        self.message = messages[-1]["content"]
        return self.client.generate(messages=messages, **settings)


@lru_cache(maxsize=None)
def generator():
    built = AnswerGenerator(ensure_config(), retriever=Found())
    built.llm_client = Model(built.llm_client)
    return built, built.config.rag.llm.model


def answer(query, documents, prompt="chat", model=None, temperature=None):
    """Orion's answer from these documents. It opens no session, so nothing is written into Orion's history."""
    if prompt not in ("chat", "chat_says_so", "api"):
        raise ValueError(f"prompt is chat, chat_says_so or api, not {prompt!r}")
    built, usual_model = generator()
    built.config.rag.llm.model = model or usual_model
    built.retriever.documents = documents
    built.llm_client.more = SAY_SO if prompt == "chat_says_so" else ""
    if prompt == "api":
        result = built.generate_rag_response(query, temperature=temperature)
    else:
        result = built.generate_chat_response(query, rag_mode="always", temperature=temperature)
    # The chat goes on without the documents if something is wrong with them, and only its metadata tells.
    if error := result.metadata.get("rag_retrieval_error") or result.metadata.get("error"):
        raise RuntimeError(f"Orion couldn't answer: {error}")
    count = result.metadata.get("num_contexts_used", 0)
    given = passages(built.llm_client.message, HEADERS[prompt.partition("_")[0]], query) if count else []
    if len(given) != count:
        raise RuntimeError(f"Orion used {count} passages, and {len(given)} were found in its message to the model")
    return {"answer": result.answer, "given": given}


def passages(message, header, query):
    """The passages as they stand in the message, each with its source. Orion leaves no line break within a text."""
    question = f"\n\nQuestion: {query}"
    if not (message.startswith(header) and message.endswith(question)):
        raise RuntimeError("Orion's message to the model isn't built as this file expects it")
    return message[len(header) : -len(question)].split("\n\n")
