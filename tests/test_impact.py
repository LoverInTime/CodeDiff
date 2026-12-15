import pytest
import z3

from codediff import differential
from codediff.cli import main
from codediff.differential import compare
from experiments.cpython_oracle import check
from experiments.impact_study import ROOT, sample


def test_sympy_exact_characterization_and_counterexample():
    args = (*sample("sympy"), "_test_pl", ["pl > 0"])
    r = compare(*args, expect_change="q == 0")
    assert r.verified and not r.expected_change
    assert r.inputs["q"] == r.inputs["pl"] > 0
    assert r.old_value is False and r.new_value is True
    r = compare(*args, expect_change="q == 0 or q == pl")
    assert r.status == "UNSAT" and r.calls == 2


def test_sympy_exact_boxes():
    r = compare(*sample("sympy"), "_test_pl", ranges={"fc": (0, 10**6), "q": (0, 14), "pl": (7, 7)})
    assert r.verified and r.impact.total == 15000015 and r.impact.changed == 2000002
    assert r.impact.regions == [((0, 10**6), (q, q), (7, 7)) for q in (0, 7)]


def test_expected_but_missing_change_and_contract_replay(monkeypatch):
    src = "def f(x): return x"
    r = compare(src, src, "f", expect_change="x==0")
    assert r.verified and r.expected_change and r.inputs == {"x": 0}
    assert r.old_value == r.new_value
    monkeypatch.setattr(differential, "run", lambda *_: 0)
    b = "def f(x): return x+1"
    assert compare(src, b, "f", expect_change="False").status == "INCOMPLETE"
    assert compare(src, b, "f", merge=True).status == "INCOMPLETE"


def test_unsupported_expressions_in_contract():
    src = "def f(x): return x"
    assert compare(src, src, "f", expect_change="exec(x)").status == "UNSUPPORTED"
    with pytest.raises(ValueError):
        compare(src, src, "f", ranges={"x": (1, 2)}, expect_change="True")


def test_nested_return_guards_block_zero_modulo():
    a = "def f(x,y):\n    if x:\n        if not y: return 99\n    else: return 0\n    return 2 % y"
    b = "def f(x,y):\n    if not x: return 0\n    if y: return 2%y\n    return 99"
    assert compare(a, b, "f", merge=True).status == "UNSAT"
    c = a.replace("if not y", "if y")
    assert compare(c, c, "f", merge=True).status == "UNSUPPORTED"


def test_negative_mod_and_zero_safety():
    a = "def f(x,y): return x%y"
    b = "def f(x,y): return 0"
    for y in (-3, -1, 2, 4):
        for x in range(-4, 5):
            r = compare(a, b, "f", [f"x=={x}", f"y=={y}"], merge=True)
            if x % y:
                assert r.verified and r.old_value == x % y
            else:
                assert r.status == "UNSAT"
    assert compare(a, a, "f", merge=True).status == "UNSUPPORTED"
    assert compare(a, a, "f", ranges={"x": (-4,4), "y": (-4,-1)}).status == "UNSAT"
    assert compare(a, a, "f", ranges={"x": (-4,4), "y": (-4,0)}).status == "UNSUPPORTED"
    assert compare(a, a, "f", ["y != 0"], merge=True).status == "UNSAT"


def test_unknown_mod_obligation_cannot_prove_equivalence(monkeypatch):
    src = "def f(x,y): return x%y"
    monkeypatch.setattr(z3.Solver, "check", lambda self: z3.unknown)
    r = compare(src, src, "f", merge=True)
    assert r.status == "UNKNOWN" and r.calls == 1


def test_euler_replay_and_independent_integer_sum():
    args = (*sample("euler"), "solution")
    assert compare(*args, merge=True).status == "UNSUPPORTED"
    r = compare(*args, ranges={"n": (1, 20000)}, exhaustive=True)
    assert r.verified and r.inputs == {"n": 13777} and r.calls == 0
    assert r.impact.changed == 2589 and r.old_value == r.new_value + 1
    numbers = range(1, 13778)
    assert r.new_value == sum(numbers)**2 - sum(i*i for i in numbers)


@pytest.mark.parametrize(("case", "name"), [("abs_val", "abs_val"), ("square", "f"), ("nor_gate", "nor_gate")])
def test_real_refactors(case, name):
    assert compare(*sample(case), name, merge=True).status == "UNSAT"


@pytest.mark.parametrize("body", ["return x/0", "return x / x", "return float(x)", "x += 1\n    return x",
                                  "return 1\n    print(x)", "if x: return 1", "if x: y=2\n    return y"])
def test_finite_mode_cannot_bypass_validation(body):
    src = "def f(x):\n    " + body
    assert compare(src, src, "f", ranges={"x": (-1, 1)}, exhaustive=True).status == "UNSUPPORTED"


def test_cli_contract(capsys):
    folder = ROOT.parent / "examples" / "sympy"
    args = ["compare", str(folder/"old.py"), str(folder/"new.py"), "--function", "_test_pl",
            "--assume", "pl > 0", "--expect-change"]
    assert main(args + ["q == 0"]) == 1
    assert "预测不变，实际变了" in capsys.readouterr().out
    assert main(args + ["q == 0 or q == pl"]) == 0
    assert "恰好" in capsys.readouterr().out


@pytest.mark.parametrize("seed", [41000, 41001, 41002, 41003, 41004, 41005])
def test_exact_impact_against_cpython(seed):
    assert check(seed, impact=True)["exact_set"]
