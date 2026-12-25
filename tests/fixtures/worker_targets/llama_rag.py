"""A real LlamaIndex index. The embedding counts animals, as in langchain_rag.py."""

from llama_index.core import VectorStoreIndex
from llama_index.core.embeddings import BaseEmbedding
from llama_index.core.schema import TextNode


class Animals(BaseEmbedding):
    def _get_text_embedding(self, text: str) -> "list[float]":
        return [float(animal in text.lower()) for animal in ("cat", "dog", "fish")]

    def _get_query_embedding(self, query: str) -> "list[float]":
        return self._get_text_embedding(query)

    async def _aget_query_embedding(self, query: str) -> "list[float]":
        return self._get_text_embedding(query)


nodes = [
    TextNode(id_="fish", text="Fish sleep with their eyes open.", metadata={"page": 1}),
    TextNode(id_="cats", text="Cats purr.", metadata={"page": 2}),
    TextNode(id_="dogs", text="Dogs chase cats.", metadata={"page": 3}),
]
retriever = VectorStoreIndex(nodes, embed_model=Animals()).as_retriever(similarity_top_k=2)
