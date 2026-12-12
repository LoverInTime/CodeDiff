import pytest

from codediff.concrete_executor import run
from codediff.parser import parse


@pytest.mark.parametrize(("expr", "x", "expected"), [
    ("min(x, -2) * -1", -7, 7), ("not (-3 < x <= 5)", 0, False),
    ("not (-3 < x <= 5)", 6, True), ("x or -7", 0, -7), ("x or -7", -4, -4),
    ("x and -7", 0, 0), ("x and -7", 8, -7), ("x + True", 4, 5),
    ("min(x, True)", 1, 1), ("max(True, x)", 1, True)])
def test_concrete_values_and_types(expr, x, expected):
    actual = run(parse(f"def f(x): return {expr}", "f"), {"x": x})
    assert actual == expected and type(actual) is type(expected)
