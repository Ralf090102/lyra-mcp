"""Functions whose parameters are hard to read or to fill."""

import datetime
import sys
from typing import TYPE_CHECKING, Annotated, Any, List, Optional

if TYPE_CHECKING:
    from nowhere import Index

unreadable = max  # a builtin that tells nobody its parameters


def positional(query: str, /) -> List[str]:
    return [query]


def annotated(
    query: str,
    limit: Optional[int] = None,
    since: datetime.date = datetime.date(2026, 1, 1),  # noqa: B008 - defaults like this are what is tested
    untyped: Any = object(),  # noqa: B008
    *rest: str,
    fast: "bool" = True,
    **extra: Any,
) -> List[str]:
    return [query, *extra]


def injected(query: str, session: Annotated[str, object()] = "") -> List[str]:
    """As in a FastAPI endpoint, whose `Depends(get_db)` shows a function's address."""
    return [query, session]


if sys.version_info >= (3, 14):

    def lazy(query: str, index: Index = None) -> List[str]:
        """Legal without quotes since 3.14: the annotation is only evaluated when somebody asks."""
        return [query]

else:

    def lazy(query: str, index: "Index" = None) -> List[str]:
        return [query]
