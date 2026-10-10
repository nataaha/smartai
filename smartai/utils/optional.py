"""Optional features and the extras that install them.

Heavy libraries (LLM clients, the vector store, PDF rendering, ML runtimes) are
optional extras of the `smartai` package, imported only when a feature is used,
so the API starts without them. A route whose extra is missing answers 503 with
the install command instead of failing at import time.
"""

from __future__ import annotations

import importlib
from types import ModuleType


class MissingExtraError(ImportError):
    """A feature was used whose optional dependencies are not installed."""

    def __init__(self, extra: str, module: str) -> None:
        super().__init__(
            f"This feature needs the '{extra}' extra (missing module '{module}'). "
            f"Install it with: uv sync --extra {extra}"
        )
        self.extra = extra
        self.module = module


def require(module: str, extra: str) -> ModuleType:
    """Import `module`, or raise `MissingExtraError` naming the extra that provides it."""
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as exc:
        raise MissingExtraError(extra, exc.name or module) from exc
