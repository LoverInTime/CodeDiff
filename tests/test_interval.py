import ast
import operator
from itertools import product
from math import inf

import pytest
import z3

from codediff.cli import main
from codediff.concrete_executor import run
from codediff.differential import compare
from codediff.interval import BOTTOM, TOP, Interval, abstract_value, refine
from codediff.parser import parse
from codediff.symbolic_executor import explore
from experiments.benchmark import REASSIGNED


def expr(source):
    return ast.parse(source, mode="eval").body


def domain():
    endpoints = [-inf, -2, -1, 0, 1, 2, inf]
    return [Interval(a, b) for a, b in product(endpoints[:-1], endpoints[1:]) if a <= b]


@pytest.mark.parametrize(("operation", "concrete"), [
    (Interval.add, operator.add), (Interval.subtract, operator.sub),
    (Interval.multiply, operator.mul), (Interval.minimum, min), (Interval.maximum, max)])
def test_interval_encloses_all_samples(operation, concrete):
    samples = {i: [x for x in range(-5, 6) if i.lower <= x <= i.upper] for i in domain()}
    for a, b in product(samples, repeat=2):
        result = operation(a, b)
        values = [concrete(x, y) for x, y in product(samples[a], samples[b])]
        assert result.lower <= min(values) <= max(values) <= result.upper
        if all(abs(bound) != inf for bound in (a.lower, a.upper, b.lower, b.upper)):
            assert result == Interval(min(values), max(values))
    assert operation(TOP, BOTTOM).empty and operation(BOTTOM, TOP).empty


def test_unbounded_arithmetic_and_bottom():
    huge = 10**500
    positive = Interval(huge, inf)
    assert positive.add(Interval(huge, huge)) == Interval(2*huge, inf)
    assert positive.multiply(Interval(-huge, -1)) == Interval(-inf, -huge)
    assert TOP.multiply(Interval(0, 0)) == Interval(0, 0)
    assert Interval(-inf, -2).multiply(Interval(-inf, -3)) == Interval(6, inf)
    assert positive.subtract(positive) == TOP
    assert positive.intersect(Interval(-inf, 0)) == BOTTOM
    assert BOTTOM.negate() == BOTTOM


@pytest.mark.parametrize(("op", "reference"), [
    ("<", operator.lt), ("<=", operator.le), (">", operator.gt), (">=", operator.ge),
    ("==", operator.eq), ("!=", operator.ne)])
@pytest.mark.parametrize("reverse", [False, True])
def test_refinement_against_exact_integer_hull(op, reference, reverse):
    for c in range(-2, 3):
        guard = expr(f"{c} {op} x" if reverse else f"x {op} {c}")
        for a, b in product(range(-3, 4), repeat=2):
            if a > b:
                continue
            env = {"x": Interval(a, b)}
            for truth in (False, True):
                branch = refine(guard, truth, env)
                values = [x for x in range(a, b+1)
                          if (reference(c, x) if reverse else reference(x, c)) == truth]
                if values:
                    assert branch["x"] == Interval(min(values), max(values))
                    assert branch is not env
                else:
                    assert branch is None
                assert env["x"] == Interval(a, b)


@pytest.mark.parametrize("source", ["x and 7", "not x", "x < 9", "x // 2", "sum(x)", "other"])
def test_unknown_value_is_top(source):
    assert abstract_value(expr(source), {"x": Interval(4, 4)}) == TOP


@pytest.mark.parametrize("source", ["x < y", "x < y + 2", "0 <= x <= 1", "x and y"])
def test_complex_guard_preserves_both_environments(source):
    env = {"x": Interval(0, 3), "y": Interval(5, 6)}
    for truth in (False, True):
        result = refine(expr(source), truth, env)
        assert result == env and result is not env


def test_reachable_path_coverage_and_sibling_environments():
    program = parse("def f(x):\n" + "\n".join("    " + line for line in REASSIGNED.splitlines()), "f")
    x = z3.Int("x")
    paths = explore(program, {"x": x}, 2, interval=True)
    assert len(paths) == 2 and paths[0].intervals is not paths[1].intervals
    for value in range(-15, 16):
        substitution = (x, z3.IntVal(value))
        hits = [p for p in paths if z3.is_true(z3.simplify(z3.substitute(z3.And(*p.conditions), substitution)))]
        assert len(hits) == 1
        path = hits[0]
        assert z3.simplify(z3.substitute(path.returned, substitution)).as_long() == run(program, {"x": value})
        for name, bounds in path.intervals.items():
            actual = z3.simplify(z3.substitute(path.env[name], substitution)).as_long()
            assert bounds.lower <= actual <= bounds.upper


def test_top_overwrites_old_information_and_replays():
    a = "def f(x):\n    y = 0\n    y = x and -7\n    if y < 0: return 1\n    return 0"
    for interval, prune in product((False, True), repeat=2):
        r = compare(a, "def f(x): return 0", "f", interval=interval, prune=prune)
        assert r.status == "SAT" and r.verified and r.inputs["x"] != 0
        assert (r.old_value, r.new_value) == (1, 0)


def test_interval_limits_and_stats():
    a = "def f(x):\n    if x > 10:\n        if x < 0: return 2\n    return 1"
    assert compare(a, a, "f", max_paths=2).status == "INCOMPLETE"
    r = compare(a, a, "f", max_paths=2, interval=True)
    assert (r.status, r.old_paths, r.new_paths, r.pairs) == ("UNSAT", 2, 2, 4)
    assert (r.exploration.states, r.exploration.pruned_branches) == (12, 2)
    assert compare(a, a, "f", max_pairs=3, interval=True).status == "INCOMPLETE"


def test_interval_unknown_and_rejected_syntax(monkeypatch):
    monkeypatch.setattr(z3.Solver, "check", lambda self: z3.unknown)
    a = "def f(x): return x"
    assert compare(a, a, "f", interval=True).status == "UNKNOWN"
    invalid = "def f(x):\n    if x > 10:\n        if x < 0: return abs(x)\n    return x"
    assert compare(a, invalid, "f", interval=True).status == "UNSUPPORTED"


def test_interval_cli(tmp_path, capsys):
    path = tmp_path / "example.py"
    path.write_text("def f(x):\n    y = 1\n    if y == 0: return x\n    return 1")
    assert main(["compare", str(path), str(path), "--function", "f", "--interval", "--prune"]) == 0
    assert "区间剪除分支 2" in capsys.readouterr().out
