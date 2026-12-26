"""A real LangChain store. The embedding counts animals, so no model is needed and scores can be worked out by hand."""

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.vectorstores import InMemoryVectorStore


class Animals(Embeddings):
    def embed_query(self, text: str) -> "list[float]":
        return [float(animal in text.lower()) for animal in ("cat", "dog", "fish")]

    def embed_documents(self, texts: "list[str]") -> "list[list[float]]":
        return [self.embed_query(text) for text in texts]


store = InMemoryVectorStore(Animals())
store.add_documents(
    [
        Document("Fish sleep with their eyes open.", metadata={"page": 1}, id="fish"),
        Document("Cats purr.", metadata={"page": 2}, id="cats"),
        Document("Dogs chase cats.", metadata={"page": 3}, id="dogs"),
    ]
)
retriever = store.as_retriever(search_kwargs={"k": 2})
