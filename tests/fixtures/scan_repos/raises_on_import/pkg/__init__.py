from pathlib import Path

(Path(__file__).parent / "imported.marker").write_text("imported")
raise RuntimeError("this package was imported")
