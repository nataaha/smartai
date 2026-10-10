"""Optional extras: a feature whose libraries are not installed answers 503, not an ImportError."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from smartai.core import dependencies
from smartai.utils.optional import MissingExtraError, require


def test_require_names_the_extra_to_install():
    with pytest.raises(MissingExtraError, match="uv sync --extra vector") as info:
        require("surely_not_an_installed_module", "vector")
    assert (info.value.extra, info.value.module) == ("vector", "surely_not_an_installed_module")
    assert require("json", "core").dumps([]) == "[]"


@pytest.fixture
def nothing_optional_installed(monkeypatch):
    def missing(module: str, extra: str):
        raise MissingExtraError(extra, module)

    monkeypatch.setattr(dependencies, "require", missing)


@pytest.mark.parametrize(
    ("provider", "extra"),
    [(dependencies.get_nlp_query_manager, "nlp"), (dependencies.get_nlp_query_agent_manager, "nlp")],
)
def test_nlp_routes_answer_503_without_the_extra(nothing_optional_installed, provider, extra):
    with pytest.raises(HTTPException) as info:
        provider()
    assert info.value.status_code == 503 and f"--extra {extra}" in info.value.detail


def test_milvus_is_connected_on_first_use_and_503_without_the_extra(nothing_optional_installed):
    request = SimpleNamespace(app=SimpleNamespace(milvus_client=None))
    with pytest.raises(HTTPException) as info:
        asyncio.run(dependencies.get_milvus_client(request))
    assert info.value.status_code == 503 and "--extra vector" in info.value.detail

    handler = object()
    request.app.milvus_client = handler
    assert asyncio.run(dependencies.get_milvus_client(request)) is handler
