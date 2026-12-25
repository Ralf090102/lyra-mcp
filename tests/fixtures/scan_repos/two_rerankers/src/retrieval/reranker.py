"""The shape of the real targets' reranker: two methods in a class, and the same names again as functions."""


class Document:
    pass


class RerankerManager:
    def __init__(self, config=None): ...

    def rerank_documents(self, query: str, documents: list[Document], top_k: int | None = None) -> list[Document]: ...

    def rerank_search_results(
        self, query: str, search_results: list[dict[str, Any]], top_k: int | None = None
    ) -> list[dict[str, Any]]: ...


def rerank_documents(query: str, documents: list[Document], config=None) -> list[Document]: ...


def rerank_search_results(query: str, search_results: list[dict[str, Any]], config=None) -> list[dict[str, Any]]: ...
