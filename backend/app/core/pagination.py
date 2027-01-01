"""Shared list-pagination contract for API endpoints.

Every JSON list endpoint accepts ``page`` (1-indexed) and ``page_size`` and
returns the same envelope::

    {"items": [...], "total": N, "page": P, "page_size": S, "pages": N}

``total`` is the full filtered count (not only the current page), and
``pages`` is the ceiling of ``total / page_size`` (0 for an empty result).
"""

from typing import Any, Iterable, Sequence

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


def resolve_query_default(value: Any) -> Any:
    """Handle FastAPI Query defaults when an endpoint is called directly."""
    return value.default if hasattr(value, "default") else value


_resolve = resolve_query_default


def page_count(total: int, page_size: int) -> int:
    return (total + page_size - 1) // page_size if total > 0 and page_size > 0 else 0


def page_envelope(
    items: Sequence[Any] | Iterable[Any],
    total: int,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    page = int(_resolve(page))
    page_size = int(_resolve(page_size))
    return {
        "items": list(items),
        "total": int(total),
        "page": page,
        "page_size": page_size,
        "pages": page_count(int(total), page_size),
    }


def paginate_sequence(
    items: Sequence[Any],
    page: int,
    page_size: int,
) -> dict[str, Any]:
    """Return one page of an in-memory sequence using the standard envelope."""
    page = int(_resolve(page))
    page_size = int(_resolve(page_size))
    total = len(items)
    start = (page - 1) * page_size
    return page_envelope(items[start : start + page_size], total, page, page_size)
