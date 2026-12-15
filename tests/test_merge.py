from itertools import product
from pathlib import Path
from textwrap import indent

import pytest
import z3

from codediff.cli import main
from codediff.differential import compare


def f(body):
    return "def f(x):\n" + indent(body, "    ")


@pytest.mark.parametrize(("a", "b"), [
    ("if x: y = x\nelse: y = 0\nreturn y", "return x"),
    ("if x < 0: return 4\ny = x\nreturn y", "return 4 if x < 0 else x"),
    ("if x > 0:\n    if x == 2: return 9\n    y = 3\nelse:\n    y = 4\nreturn y",
     "if x == 2: return 9\nreturn 3 if x > 0 else 4"),
    ("if x:\n    if x > 2: return 3\n    y = 4\nelse:\n    if x < -2: return 1\n    y = 5\nreturn y",
     "return 3 if x > 2 else 4 if x else 5"),
    ("if x: return 0\nelse: return 1\nreturn 4", "return not x"),
    ("return (x//3)*3 + x%3", "return x"),
    ("return int(bool(x))", "return x != 0"),
    ("return x**2", "return x*x"),
])
def test_merged_semantics(a, b):
    r = compare(f(a), f(b), "f", merge=True)
    assert (r.status, r.calls, r.pairs, r.old_paths) == ("UNSAT", 1, 0, None)
    assert r.formula_nodes > 0
    assert compare(f(a), f(b), "f").status == "UNSAT"


@pytest.mark.parametrize("body", [
    "if x: y=1\nreturn y", "if x: return 4", "return 1\nwhile x: pass",
    "return 1 if x else abs(x)", "return x**3", "return x//0", "return x%-2",
    "return x/2", "return x//x", "int = 4\nreturn int", "return int(x,2)",
])
def test_merge_never_hides_invalid_source(body):
    assert compare(f(body), f(body), "f", merge=True).status == "UNSUPPORTED"


def test_new_syntax_still_checks_all_metadata():
    for src in ('def f(x: print(1)): return x', 'def f(x) -> float: return x',
                'def bool(x): return 5\ndef f(x): return bool(x)',
                'def f(x):\n    "doc"\n    "other"\n    return 0'):
        assert compare(src, src, "f", merge=True).status == "UNSUPPORTED"


def test_cross_branch_witness_and_assumption():
    old = f("if x > 0: return 1\nreturn 0")
    new = old.replace("> 0", ">= 0")
    r = compare(old, new, "f", merge=True, trace=True)
    assert r.verified and r.inputs == {"x": 0}
    assert r.old_trace[0][1] is False and r.new_trace[0][1] is True
    assert compare(old, new, "f", ["x != 0"], merge=True).status == "UNSAT"


def test_nonshared_first_line_and_many_joins():
    a = f("y=x\n" + "".join(f"if x % {i+2}: y=y+{i}\n" for i in range(32)) + "return y")
    b = a.replace("y=x", "y=x+0")
    assert compare(a, b, "f", shared_prefix=True).status == "INCOMPLETE"
    r = compare(a, b, "f", merge=True)
    assert r.status == "UNSAT" and r.formula_nodes < 1024 and r.calls == 1


@pytest.mark.parametrize("exhaustive", [False, True])
def test_disconnected_holes_and_negative_values(exhaustive):
    r = compare(f("return 0"), f("return x*x >= 4"), "f", ["x != -3"],
                ranges={"x": (-4, 4)}, exhaustive=exhaustive)
    assert r.verified and r.inputs == {"x": -4}
    assert (r.impact.total, r.impact.eligible, r.impact.changed) == (9, 8, 5)
    assert r.impact.regions == [((-4, -4),), ((-2, -2),), ((2, 4),)]


def test_boxes_are_disjoint_and_exact():
    a = "def f(x,y): return y if x else x"
    b = "def f(x,y): return 1"
    r = compare(a, b, "f", ["x < y or x == 1"], ranges={"y": (-3, 3), "x": (-3, 3)})
    assert r.impact.names == ("x", "y")
    points = [p for box in r.impact.regions for p in product(*(range(l, h+1) for l,h in box))]
    valid = [(x,y) for x,y in product(range(-3,4), repeat=2) if x < y or x == 1]
    assert len(valid) == r.impact.eligible
    assert sorted(points) == [(x,y) for x,y in valid if (y if x else x) != 1]
    assert len(points) == r.impact.changed


def test_large_range_and_empty_assumptions():
    a, b = f("return x>=99"), f("return x>=109")
    r = compare(a, b, "f", ranges={"x": (0, 10**12)})
    assert r.calls < 200 and r.impact.regions == [((99, 108),)]
    r = compare(a, b, "f", ["x<0"], ranges={"x": (0, 10**12)})
    assert r.status == "UNSAT" and r.impact.eligible == 0


def test_refuse_partial_impact(monkeypatch):
    a, b = f("return x"), f("return 0")
    args = (a, b, "f")
    bounds = {"x": (-5, 5)}
    for opts in ({"max_checks": 1}, {"exhaustive": True, "max_points": 10}):
        r = compare(*args, ranges=bounds, **opts)
        assert r.status == "INCOMPLETE" and r.impact is None
    for bad in ({}, {"x": (4,0)}, {"x": (0,1), "y": (1,1)}):
        assert compare(*args, ranges=bad).status == "UNSUPPORTED"
    monkeypatch.setattr(z3.Solver, "check", lambda self: z3.unknown)
    for opts in ({"merge": True}, {"ranges": bounds}):
        r = compare(*args, **opts)
        assert r.status == "UNKNOWN" and r.impact is None


def test_impact_cli(capsys):
    p = Path(__file__).resolve().parents[1] / "examples" / "shipping"
    args = ["compare", str(p/"old.py"), str(p/"new.py"), "--function", "shipping",
            "--range", "amount", "0", "1000000", "--range", "member", "0", "1"]
    assert main(args) == 1
    out = capsys.readouterr().out
    assert "结果改变 10 " in out and "[99, 108]" in out and "member = 0" in out
    for extra in (["--range", "member", "0", "1"], ["--prune"], ["--merge", "--exhaustive"]):
        with pytest.raises(SystemExit):
            main(args + extra)
