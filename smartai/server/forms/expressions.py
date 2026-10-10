"""The form engine's expression language — evaluated here and, identically, in
`ui/src/forms/expressions.ts`.

Expressions are plain JSON, never code: nothing stored in a form definition is
ever passed to `eval`. The two evaluators are kept in step by the shared cases in
`spec/expression_cases.json`, which both test suites run.

    literal        10, "UG", true, null, {"literal": {...}}
    field          {"field": "age"}  {"field": "age", "source": "previous"}
    comparison     {"field": "age", "gte": 18}
                   {"field": "age", "operator": "gte", "value": 18}
                   {"operator": "gt", "left": <expr>, "right": <expr>}
    logic          {"all": [...]}  {"any": [...]}  {"not": <expr>}   (and/or are aliases)
    arithmetic     add subtract multiply divide mod min max round ceil floor abs
    text           {"concat": [...]}
    conditional    {"if": {"condition": <expr>, "then": <expr>, "else": <expr>}}

Missing values are `None`. Arithmetic on a missing or non-numeric operand gives
`None` rather than an error, so a half-filled form never fails to evaluate.
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable, Iterable, Mapping, Optional

from pydantic import BaseModel, Field

__all__ = (
    "EvalContext",
    "check",
    "ExpressionCycleError",
    "ExpressionError",
    "dependencies",
    "evaluate",
    "get_path",
    "is_empty",
    "topological_order",
    "truthy",
)

SOURCES = ("current", "previous", "initial", "user")

#: Comparison operators, by canonical name.
_ALIASES = {
    "equals": "eq",
    "notEquals": "ne",
    "neq": "ne",
    "notIn": "nin",
    "notEmpty": "notEmpty",
}
COMPARISONS = ("eq", "ne", "gt", "gte", "lt", "lte", "in", "nin", "contains", "empty", "notEmpty")
_VARIADIC = ("add", "subtract", "multiply", "divide", "mod", "min", "max")
_UNARY = ("ceil", "floor", "abs")
_LOGIC = {"all": "all", "and": "all", "any": "any", "or": "any"}
#: Strings read as numbers — narrower than `float()`, to match the TypeScript evaluator.
_NUMERIC = re.compile(r"^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*$")


class ExpressionError(ValueError):
    """The expression is not valid in this language."""


class ExpressionCycleError(ExpressionError):
    """Calculated fields depend on each other in a loop."""


class EvalContext(BaseModel):
    """The values an expression can read."""

    current: dict[str, Any] = Field(default_factory=dict)
    previous: dict[str, Any] = Field(default_factory=dict)
    initial: dict[str, Any] = Field(default_factory=dict)
    user: dict[str, Any] = Field(default_factory=dict)


# ── values ────────────────────────────────────────────────────────────────────


def get_path(data: Any, path: str) -> Any:
    """`a.b.0.c` inside nested dicts/lists; `None` when any step is missing."""
    value = data
    for part in path.split("."):
        if isinstance(value, Mapping):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def truthy(value: Any) -> bool:
    """False for null, false, 0, "" and empty lists/objects (unlike JavaScript)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return not is_empty(value)


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    if isinstance(value, str) and _NUMERIC.match(value):
        number = float(value)
        return number if math.isfinite(number) else None
    return None


def _tidy(value: float) -> Any:
    """Whole floats become ints, so 10 / 2 is 5 in Python as it is in JavaScript."""
    if not math.isfinite(value):
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if _is_number(left) != _is_number(right):
        return False
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        return left.keys() == right.keys() and all(_equal(left[k], right[k]) for k in left)
    return left == right


def _ordered(left: Any, right: Any, test: Callable[[Any, Any], bool]) -> bool:
    if _is_number(left) and _is_number(right):
        return test(left, right)
    if isinstance(left, str) and isinstance(right, str):
        return test(left, right)
    return False


def _compare(operator: str, left: Any, right: Any) -> bool:
    op = _ALIASES.get(operator, operator)
    if op == "eq":
        return _equal(left, right)
    if op == "ne":
        return not _equal(left, right)
    if op == "gt":
        return _ordered(left, right, lambda a, b: a > b)
    if op == "gte":
        return _ordered(left, right, lambda a, b: a >= b)
    if op == "lt":
        return _ordered(left, right, lambda a, b: a < b)
    if op == "lte":
        return _ordered(left, right, lambda a, b: a <= b)
    if op in ("in", "nin"):
        found = isinstance(right, list) and any(_equal(left, item) for item in right)
        return found if op == "in" else not found
    if op == "contains":
        if isinstance(left, str):
            return isinstance(right, str) and right in left
        return isinstance(left, list) and any(_equal(item, right) for item in left)
    if op == "empty":
        # `{"empty": false}` asks for the opposite; the bare operator form means "is empty".
        return is_empty(left) if right is None or truthy(right) else not is_empty(left)
    if op == "notEmpty":
        return not is_empty(left)
    raise ExpressionError(f"unknown comparison operator: {operator}")


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        value = _tidy(value)
        return "" if value is None else repr(value)
    return str(value)


def _round(value: float, digits: float) -> float:
    """Half away from zero — Python's and JavaScript's built-ins disagree on ties."""
    factor = 10 ** int(digits)
    return math.copysign(math.floor(abs(value) * factor + 0.5) / factor, value)


# ── evaluation ────────────────────────────────────────────────────────────────


def _arguments(raw: Any) -> list[Any]:
    return raw if isinstance(raw, list) else [raw]


def _arithmetic(name: str, values: list[Any]) -> Any:
    numbers = [_number(value) for value in values]
    if name in ("min", "max"):
        present = [n for n in numbers if n is not None]
        if not present:
            return None
        return _tidy(min(present) if name == "min" else max(present))
    if not numbers or any(n is None for n in numbers):
        return None
    result = numbers[0]
    for operand in numbers[1:]:
        if name == "add":
            result += operand
        elif name == "subtract":
            result -= operand
        elif name == "multiply":
            result *= operand
        elif operand == 0:
            return None
        elif name == "divide":
            result /= operand
        else:  # mod: the sign follows the dividend, as `%` does in JavaScript
            result = math.fmod(result, operand)
    return _tidy(result)


def evaluate(expression: Any, context: EvalContext) -> Any:
    """The value of `expression` against `context`."""
    if isinstance(expression, list):
        return [evaluate(item, context) for item in expression]
    if not isinstance(expression, Mapping):
        return expression
    if "literal" in expression:
        return expression["literal"]

    for key, kind in _LOGIC.items():
        if key in expression:
            results = (truthy(evaluate(item, context)) for item in _arguments(expression[key]))
            return all(results) if kind == "all" else any(results)
    if "not" in expression:
        return not truthy(evaluate(expression["not"], context))

    if "if" in expression:
        branch = expression["if"]
        if not isinstance(branch, Mapping) or "condition" not in branch:
            raise ExpressionError('"if" needs {"condition", "then", "else"}')
        chosen = "then" if truthy(evaluate(branch["condition"], context)) else "else"
        return evaluate(branch.get(chosen), context)

    if "field" in expression:
        value = get_path(getattr(context, _source(expression)), str(expression["field"]))
        if "operator" in expression:
            return _compare(str(expression["operator"]), value, evaluate(expression.get("value"), context))
        shorthand = [key for key in expression if _ALIASES.get(key, key) in COMPARISONS]
        if shorthand:
            return all(_compare(key, value, evaluate(expression[key], context)) for key in shorthand)
        return value

    if "operator" in expression:
        return _compare(
            str(expression["operator"]),
            evaluate(expression.get("left"), context),
            evaluate(expression.get("right"), context),
        )

    for name in _VARIADIC:
        if name in expression:
            return _arithmetic(name, [evaluate(item, context) for item in _arguments(expression[name])])
    if "round" in expression:
        arguments = [_number(evaluate(item, context)) for item in _arguments(expression["round"])]
        if not arguments or arguments[0] is None:
            return None
        digits = arguments[1] if len(arguments) > 1 and arguments[1] is not None else 0
        return _tidy(_round(arguments[0], digits))
    for name in _UNARY:
        if name in expression:
            number = _number(evaluate(_arguments(expression[name])[0], context))
            if number is None:
                return None
            return _tidy(float({"ceil": math.ceil, "floor": math.floor, "abs": abs}[name](number)))
    if "concat" in expression:
        return "".join(_text(evaluate(item, context)) for item in _arguments(expression["concat"]))

    raise ExpressionError(f"unknown expression: {sorted(expression)}")


def _source(expression: Mapping[str, Any]) -> str:
    source = expression.get("source") or ("previous" if expression.get("previous") is True else "current")
    if source not in SOURCES:
        raise ExpressionError(f"unknown field source: {source}")
    return source


def check(expression: Any) -> None:
    """Raise `ExpressionError` unless every part of `expression` is in the language.

    Evaluation short-circuits, so a definition is checked with this walk instead.
    """
    if isinstance(expression, list):
        for item in expression:
            check(item)
        return
    if not isinstance(expression, Mapping) or "literal" in expression:
        return
    if "if" in expression:
        branch = expression["if"]
        if not isinstance(branch, Mapping) or "condition" not in branch:
            raise ExpressionError('"if" needs {"condition", "then", "else"}')
        for part in ("condition", "then", "else"):
            check(branch.get(part))
        return
    known = (*_LOGIC, "not", "field", "operator", *_VARIADIC, "round", *_UNARY, "concat")
    if not any(key in expression for key in known):
        raise ExpressionError(f"unknown expression: {sorted(expression)}")
    if "field" in expression:
        _source(expression)
    if "operator" in expression and _ALIASES.get(expression["operator"], expression["operator"]) not in COMPARISONS:
        raise ExpressionError(f"unknown comparison operator: {expression['operator']}")
    for key, value in expression.items():
        if key not in ("field", "source", "operator", "previous"):
            check(value)


# ── dependencies ──────────────────────────────────────────────────────────────


def dependencies(expression: Any) -> set[str]:
    """Paths of the *current* fields `expression` reads."""
    found: set[str] = set()
    if isinstance(expression, list):
        for item in expression:
            found |= dependencies(item)
    elif isinstance(expression, Mapping):
        if "literal" in expression:
            return found
        if "field" in expression and _source(expression) == "current":
            found.add(str(expression["field"]))
        for key, value in expression.items():
            if key not in ("field", "source", "operator", "previous"):
                found |= dependencies(value)
    return found


def topological_order(graph: Mapping[str, Iterable[str]]) -> list[str]:
    """Order the targets in `graph` (target -> fields it reads) so each comes after
    the targets it depends on. Raises `ExpressionCycleError` naming the loop."""
    order: list[str] = []
    done: set[str] = set()
    trail: list[str] = []

    def visit(target: str) -> None:
        if target in done:
            return
        if target in trail:
            loop = trail[trail.index(target) :] + [target]
            raise ExpressionCycleError("Circular calculation dependency: " + " → ".join(loop))
        trail.append(target)
        for dependency in sorted(graph[target]):
            # A dependency on `a.b` is a dependency on the calculated field `a`, too.
            for candidate in (dependency, dependency.split(".")[0]):
                if candidate in graph:
                    visit(candidate)
                    break
        trail.pop()
        done.add(target)
        order.append(target)

    for target in graph:
        visit(target)
    return order
