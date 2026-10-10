"""The expression language: the shared conformance cases, plus dependency ordering.

`smartai/server/forms/spec/expression_cases.json` is also run by the TypeScript
evaluator (`ui/src/forms/expressions.test.ts`); a case added there covers both.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from smartai.server.forms import expressions
from smartai.server.forms.expressions import (
    EvalContext,
    ExpressionCycleError,
    ExpressionError,
    check,
    dependencies,
    evaluate,
    topological_order,
)

SPEC = json.loads((Path(expressions.__file__).parent / "spec" / "expression_cases.json").read_text())
CONTEXT = EvalContext(**SPEC["context"])


@pytest.mark.parametrize("case", SPEC["cases"], ids=lambda case: case["name"])
def test_conformance_case(case):
    result = evaluate(case["expression"], CONTEXT)
    assert result == case["expected"]
    # 1 == True and 5 == 5.0 in Python; the JSON the client sees must match exactly.
    assert json.dumps(result) == json.dumps(case["expected"])
    check(case["expression"])


@pytest.mark.parametrize("case", SPEC["errors"], ids=lambda case: case["name"])
def test_invalid_expressions_are_rejected(case):
    with pytest.raises(ExpressionError):
        evaluate(case["expression"], CONTEXT)
    with pytest.raises(ExpressionError):
        check(case["expression"])


def test_check_finds_errors_that_evaluation_short_circuits_past():
    expression = {"any": [{"field": "Y", "eq": 10}, {"explode": 1}]}
    assert evaluate(expression, CONTEXT) is True
    with pytest.raises(ExpressionError):
        check(expression)


@pytest.mark.parametrize("case", SPEC["dependencies"], ids=lambda case: json.dumps(case["expression"])[:60])
def test_dependencies(case):
    assert sorted(dependencies(case["expression"])) == case["expected"]


def test_calculations_are_ordered_by_dependency():
    graph = {"total": {"subtotal", "tax"}, "tax": {"subtotal"}, "subtotal": {"quantity", "price"}}
    assert topological_order(graph) == ["subtotal", "tax", "total"]


def test_a_nested_path_depends_on_its_calculated_parent():
    assert topological_order({"label": {"totals.sum"}, "totals": {"a"}}) == ["totals", "label"]


def test_circular_calculations_are_reported_with_their_path():
    with pytest.raises(ExpressionCycleError, match="A → B → A"):
        topological_order({"A": {"B"}, "B": {"A"}})
