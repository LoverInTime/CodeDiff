from pathlib import Path
from textwrap import indent

import pytest
import z3

from codediff import differential
from codediff.cli import main
from codediff.differential import compare

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "overlap"


def fn(body):
    return "def f(x):\n" + indent(body, "    ")


def check(a, b, **kwargs):
    return compare(fn(a), fn(b), "f", **kwargs)


def test_overlap():
    a, b = [(EXAMPLE / name).read_text() for name in ("old.py", "new.py")]
    r = compare(a, b, "overlap", ["a <= b", "c <= d"])
    assert r.status == "SAT" and r.verified
    a, b, c, d = (r.inputs[k] for k in "abcd")
    assert a <= b and c <= d and max(a, c) == min(b, d)
    assert r.old_value is True and r.new_value is False


def test_equivalent_refactor():
    r = check("if x > 0:\n    return x * 2\nelse:\n    return x * 2", "return 2*x")
    assert (r.status, r.old_paths, r.new_paths, r.calls) == ("UNSAT", 2, 1, 2)


NESTED = """y = -x
if x > 0:
    y = x + 1
    if x > 10:
        return y * 2
else:
    pass
return y"""


@pytest.mark.parametrize("prune", [False, True])
def test_nested_environment_and_early_return(prune):
    ref = """if x > 10:
    return 2*x + 2
if x > 0:
    return 1+x
return -x"""
    r = check(NESTED, ref, prune=prune)
    assert (r.status, r.old_paths, r.new_paths, r.pairs) == ("UNSAT", 3, 3, 9)
    assert r.calls + r.skipped == 9
    assert bool(r.skipped) == prune


def test_zero_and_assumption():
    body = "if x == 0:\n    return 1\nreturn x"
    r = check(body, "return x")
    assert r.inputs == {"x": 0} and r.verified
    assert check(body, "return x", assumes=["x != 0"]).status == "UNSAT"


@pytest.mark.parametrize("body", ["while x: pass", "for i in x: pass", "return abs(x)",
    "return 1\nprint(x)", "return [x]", "return x / 2", "return 3.0",
    "if x: return 0", "if x: y=1\nreturn y", "return min(x)", "return max(x, 2, 3)",
    "min = x\nreturn min(x, x)", "return f(x)", "return", "x += 1", "return x.a"])
def test_rejects(body):
    r = check(body, body)
    assert r.status == "UNSUPPORTED" and r.reason


@pytest.mark.parametrize(("a", "b"), [
    ("return (x and -7) or 4", "if x != 0: return -7\nreturn 4"),
    ("return not (-3 < x <= -1)", "return x <= -3 or x >= 0"),
    ("return (x == -5)*x*x", "if x != -5: return 0\nreturn 25"),
    ("return min(x, max(x, 1))", "return x"),
    ("return True", "return 1"),
    ("return 123456789012345678901234567890*x", "return x*123456789012345678901234567890")])
def test_numeric_semantics(a, b):
    assert check(a, b).status == "UNSAT"


@pytest.mark.parametrize(("a", "b", "assumes"), [
    (fn("return x"), "def f(y): return y", []),
    (fn("return x"), "def f(x=1): return x", []),
    (fn("return x"), fn("return x"), ["y < 0"]),
    (fn("return x"), fn("return x"), ["f(x)"]),
    ("import math\n" + fn("return x"), fn("return x"), []),
    ("def f(:", fn("return x"), [])])
def test_invalid_programs(a, b, assumes):
    assert compare(a, b, "f", assumes).status == "UNSUPPORTED"


@pytest.mark.parametrize("limit", [{"max_paths": 2}, {"max_pairs": 3}])
def test_incomplete(limit):
    r = check(NESTED, NESTED, **limit)
    assert r.status == "INCOMPLETE" and r.reason


def test_unknown_is_retained(monkeypatch):
    original = z3.Solver.check
    outcomes = iter([True, False])
    def controlled(solver):
        return z3.unknown if next(outcomes) else original(solver)
    monkeypatch.setattr(z3.Solver, "check", controlled)
    assert check("if x: return x\nreturn 0", "return x").status == "UNKNOWN"


def test_replay_failure(monkeypatch):
    monkeypatch.setattr(differential, "run", lambda *_: 0)
    assert check("return x", "return x+1").status == "INCOMPLETE"


def test_cli(capsys):
    argv = ["compare", str(EXAMPLE / "old.py"), str(EXAMPLE / "new.py"), "--function", "overlap",
            "--assume", "a <= b", "--assume", "c <= d", "--prune"]
    assert main(argv) == 1
    assert "具体执行验证通过" in capsys.readouterr().out
    assert main(argv + ["--assume", "a > b"]) == 0
    assert main(argv + ["--assume", "z"]) == 2
