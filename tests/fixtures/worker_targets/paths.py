"""Where a target finds its modules, before and after it changes the working directory."""

from __future__ import annotations

import os
import sys


def search_path(query: str) -> list[str]:
    return sys.path


def moves(query: str) -> list[str]:
    os.chdir(query)
    return [os.getcwd()]


def imports_late(query: str) -> list[str]:
    import only_imported_late

    return [only_imported_late.NAME]
