import random
from itertools import product
from textwrap import indent

import pytest
import z3

from codediff.cli import main
from codediff.concrete_executor import run
from codediff.differential import compare
from codediff.interval import Interval, TOP, initial_bounds
from codediff.parser import assumption, parse
from codediff.symbolic_executor import ExplorationStats, State, fork, resume
from experiments.change_aware import experiment


def fn(body):
    return "def f(x):\n" + indent(body, "    ")


def test_initial_constraints_and_empty_domain():
    args = ("x", "y", "z")
    nodes = [assumption(s, args) for s in ("x != 0", "0 <= x <= 4 and -1 >= y", "z + x < 5 or z == 9")]
    assert initial_bounds(args, nodes) == {"x": Interval(1, 4), "y": Interval(upper=-1), "z": TOP}
    a, b = fn("if x <= 0: return 7\nreturn x"), fn("return x")
    r = compare(a, b, "f", ["0 < x"], interval=True)
    assert (r.status, r.old_paths, r.exploration.pruned_branches) == ("UNSAT", 1, 1)
    assert compare(a, b, "f", ["x*x == 4", "x > 0"], interval=True).status == "UNSAT"
    # Complex assumption still reaches the solver and excludes the only difference.
    assert compare(fn("return x == 9"), fn("return 0"), "f", ["x*x == 4"], interval=True).status == "UNSAT"
    r = compare(a, b, "f", ["x < 0", "0 <= x"], interval=True, shared_prefix=True)
    assert (r.status, r.old_paths, r.new_paths, r.calls) == ("UNSAT", 0, 0, 0)


def test_location_independence_and_partitioning():
    common = "y = 1\nif x >= 0:\n    if x == 0: y = 2\nelse: y = 3\n"
    a = fn(common + "return y")
    b = "\n\n" + fn(common.replace("y = 1", "y=1  # same") + "return y + 0")
    r = compare(a, b, "f", shared_prefix=True)
    assert (r.status, r.prefix_length, r.old_paths, r.new_paths, r.pairs) == ("UNSAT", 2, 3, 3, 3)
    assert compare(a, b, "f").pairs == 9


def test_identical_and_early_returns():
    a = fn("if x: return 17\nreturn 2")
    r = compare(a, a, "f", shared_prefix=True)
    assert (r.status, r.old_paths, r.new_paths, r.common_returns, r.calls) == ("UNSAT", 2, 2, 2, 0)
    b = a.replace("return 2", "return 3")
    r = compare(a, b, "f", shared_prefix=True)
    assert (r.common_returns, r.pairs, r.verified, r.inputs) == (1, 1, True, {"x": 0})


def test_no_prefix_uses_baseline():
    a, b = fn("if x: return 1\nreturn x"), fn("if not x: return 0\nreturn 1")
    reports = [compare(a, b, "f", shared_prefix=s, resync=s) for s in (False, True)]
    assert all(r.status == "UNSAT" and r.prefix_length == 0 and r.calls == 4 for r in reports)
    assert reports[0].exploration == reports[1].exploration


def test_forks_own_mutable_state_and_resume():
    x = z3.Int("x")
    stats = ExplorationStats()
    state = State({"x": x}, intervals={"x": TOP})
    a, b = fork(state, stats), fork(state, stats)
    a.env["x"] = z3.IntVal(8)
    a.intervals["x"] = Interval(8, 8)
    assert b.env["x"] is x and state.intervals["x"] == b.intervals["x"] == TOP
    body = parse(fn("x = x + 1\nreturn x"), "f").body
    end, = resume(body, a, 1, stats)
    assert z3.simplify(end.returned).as_long() == 9 and end.intervals["x"] == Interval(9, 9)


@pytest.mark.parametrize(("shared", "interval", "prune"), product((False, True), repeat=3))
def test_switch_combinations(shared, interval, prune):
    a = fn("y = 0\nif x != 0: y = x\nif y == -2: return 1\nreturn 0")
    b = a.replace("y == -2", "y < -2")
    r = compare(a, b, "f", ["-2 <= x <= 3"], shared_prefix=shared, interval=interval, prune=prune)
    assert r.status == "SAT" and r.verified and r.inputs == {"x": -2}
    assert (r.old_value, r.new_value) == (1, 0)


def test_resource_limits_across_groups_and_unknown(monkeypatch):
    common = "if x: pass\n"
    a = fn(common + "if x > 1: return 1\nreturn 2")
    b = fn(common + "if x >= 2: return 1\nreturn 2")
    for limits in ({"max_paths": 3}, {"max_pairs": 7}, {"max_paths": 1}):
        assert compare(a, b, "f", shared_prefix=True, **limits).status == "INCOMPLETE"
    original = z3.Solver.check
    first = [True]
    def check(solver):
        return z3.unknown if first and first.pop() else original(solver)
    monkeypatch.setattr(z3.Solver, "check", check)
    assert compare(a, b, "f", shared_prefix=True).status == "UNKNOWN"


@pytest.mark.parametrize("body", ["if x: return 1", "return 1\nabs(x)", "if x: y = 2\nreturn y"])
def test_identical_does_not_hide_unsupported(body):
    assert compare(fn(body), fn(body), "f", resync=True).status == "UNSUPPORTED"


def test_invalid_syntax_in_empty_domain():
    a = fn("return abs(x)")
    assert compare(a, a, "f", ["x < 0", "x >= 0"], interval=True, resync=True).status == "UNSUPPORTED"


def test_resync_checks_reads_before_overwrites():
    a = fn("pass\ny = x+1\nz = y+3\ny = 0\nreturn z")
    b = a.replace("y = x+1", "y = x+2")
    r = compare(a, b, "f", resync=True)
    assert r.status == "SAT" and r.verified and r.resynced == 0
    a, b = (s.replace("z = y+3", "z = x+3") for s in (a, b))
    r = compare(a, b, "f", resync=True)
    assert (r.status, r.resynced, r.calls, r.old_paths, r.new_paths) == ("UNSAT", 1, 0, 1, 1)


def test_cli(tmp_path, capsys):
    path = tmp_path / "case.py"
    path.write_text(fn("if x > 0: return 1\nreturn 0"))
    assert main(["compare", str(path), str(path), "--function", "f", "--shared-prefix", "--interval", "--prune"]) == 0
    assert "公共返回 2" in capsys.readouterr().out


def test_small_benchmark():
    raw, summary = experiment([1], 0, 2)
    assert len(raw) == len(summary)*2 and all(row["elapsed_ms"] >= 0 for row in summary)
    refactor = {r["strategy"]: r for r in summary if r["case"] == "late_refactor"}
    assert refactor["basic"]["pairs"] == 4 and refactor["shared"]["pairs"] == 2
    assert refactor["basic"]["duplicate_prefix_steps"] == refactor["shared"]["saved_prefix_steps"]


def test_seeded_generated_programs_against_exhaustive_oracle():
    rng = random.Random(3017)
    expressions = ["x", "z", "x-z", "min(x,z)", "-x*z", "x and z", "x+z"]
    guards = ["x < z", "z >= 0", "x == -1", "y != 1"]
    seen = set()
    for index in range(48):
        lines = ["y = " + rng.choice(expressions)]
        for _ in range(rng.randint(1, 3)):
            guard, value = rng.choice(guards), rng.choice(expressions)
            lines.append(f"if {guard}: y = y + ({value})")
        lines.append("return y")
        edited = lines.copy()
        if index % 4 == 0:
            edited[-1] = "return y + 0"
        elif index % 4 == 1:
            edited[-1] = f"return y + (x == {rng.randint(-2,2)})"
        else:
            pos = rng.randrange(len(lines)-1)
            edited[pos] = "y = " + rng.choice(expressions)
            if index % 4 == 3:
                lines.insert(-1, "y = z")
                edited.insert(-1, "y = z")
        sources = ["def f(x, z):\n" + indent("\n".join(body), "    ") for body in (lines, edited)]
        programs = [parse(src, "f") for src in sources]
        def outputs(x, z):
            return tuple(run(program, {"x": x, "z": z}) for program in programs)
        witnesses = {(x, z) for x, z in product(range(-2, 3), repeat=2)
                     if len(set(outputs(x, z))) == 2}
        expected = "SAT" if witnesses else "UNSAT"
        seen.add(expected)
        for opts in ({}, {"shared_prefix": True}, {"interval": True, "prune": True, "resync": True}):
            r = compare(*sources, "f", ["-2 <= x <= 2", "-2 <= z <= 2"], **opts)
            assert r.status == expected, (index, sources, opts)
            if witnesses:
                inp = (r.inputs["x"], r.inputs["z"])
                assert r.verified and inp in witnesses and outputs(*inp) == (r.old_value, r.new_value)
    assert seen == {"SAT", "UNSAT"}
