from pathlib import Path

(Path(__file__).parent / "imported.marker").write_text("imported")
raise RuntimeError("this module was imported")


class Retriever:
    def retrieve(self, query): ...
