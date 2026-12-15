import sys

import pytest
import z3

from codediff.cli import main, printable
from codediff.differential import compare
from experiments.cpython_oracle import check


def test_module_can_replace_cpython_builtin_lookup():
    new = "def f(x): return min(x,1)"
    old = "def __builtins__(): pass\n" + new
    scope = {}
    exec(old, scope)  # fixed, project-authored reproducer
    with pytest.raises(TypeError):
        scope["f"](2)
    for options in ({}, {"resync": True}, {"interval": True}):
        assert compare(old, new, "f", **options).status == "UNSUPPORTED"


def test_host_decimal_conversion_limit():
    limit = getattr(sys, "get_int_max_str_digits", lambda: 0)()
    if not limit:
        pytest.skip("host has no decimal conversion limit")
    # Python permits hexadecimal literals of this size.
    src = "def f(): return 0x1" + "0"*limit
    assert compare(src, "def f(): return 0", "f").status == "INCOMPLETE"
    value = 16**limit
    assert printable(value) == hex(value)


def test_z3_timeout_does_not_wrap():
    src = "def f(): return 1"
    with pytest.raises(ValueError, match="timeout_ms"):
        compare(src, src, "f", timeout_ms=2**32)
    with pytest.raises(SystemExit) as error:
        main(["compare", "old", "new", "--function", "f", "--timeout-ms", str(2**32)])
    assert error.value.code == 2


def test_resync_read_missing_only_on_new_side():
    left = "def f(x):\n    pass\n    y = 1\n    z = y\n    return 0"
    right = left.replace("y = 1", "if x: y = 1")
    assert compare(left, right, "f", resync=True).status == "UNSUPPORTED"
    # Resync candidate: dead read precedes first definition on the new side.
    left = left.replace("return 0", "y = 8\n    return 0")
    right = left.replace("y = 1", "pass")
    assert compare(left, right, "f", resync=True).status == "UNSUPPORTED"


@pytest.mark.parametrize("options", [{"max_pairs": 1.5}, {"max_paths": float("nan")}])
def test_integral_resource_budgets(options):
    with pytest.raises(ValueError):
        compare("def f(): return 0", "def f(): return 0", "f", **options)


def test_cli_non_text_codec(tmp_path, capsys):
    source = tmp_path / "bad.py"
    source.write_bytes(b"# coding: base64\ndef f(): return 1\n")
    assert main(["compare", str(source), str(source), "--function", "f"]) == 2
    assert "读取源文件失败" in capsys.readouterr().err


def test_necessary_unknown_then_pair_budget(monkeypatch):
    monkeypatch.setattr(z3.Solver, "check", lambda self: z3.unknown)
    a = "def f(x):\n    if x: return 0\n    return 1"
    assert compare(a, "def f(x): return 2", "f", max_pairs=1).status == "INCOMPLETE"


@pytest.mark.parametrize("seed", [41000, 41001, 41002, 41003, 41004, 41005])
def test_trusted_cpython_oracle(seed):
    check(seed)


@pytest.mark.parametrize("opts", [
    {},
    {"merge": True},
    {"interval": True, "resync": True, "prune": True},
    {"ranges": {"x": (-1, 1), "x0": (-1, 1)}},
    {"ranges": {"x": (-1, 1), "x0": (-1, 1)}, "exhaustive": True},
    {"expect_change": "False"},
])
def test_single_assumption_is_not_split_into_characters(opts):
    old = "def f(x, x0): return 0"
    new = "def f(x, x0): return x0"
    # Reading 'x0' as two predicates would add an always-false '0'.
    r = compare(old, new, "f", assumes="x0", **opts)
    assert r.status == "SAT" and r.verified and r.inputs["x0"] != 0
    if "ranges" in opts:
        assert (r.impact.eligible, r.impact.changed) == (6, 6)


def test_assumption_list_stays_conjunctive():
    args = ("def f(x): return x", "def f(x): return 0", "f")
    assert compare(*args, assumes="x > 0").status == "SAT"
    assert compare(*args, assumes=["x > 0", "x <= 0"]).status == "UNSAT"


def test_range_list_does_not_crash_the_api():
    src = "def f(x): return x"
    assert compare(src, src, "f", ranges=[["x", 0, 1]]).status == "UNSUPPORTED"


def test_trace_falls_back_to_source_on_deep_ast(tmp_path, capsys, monkeypatch):
    import ast

    def too_deep(node):
        raise RecursionError

    a, b = tmp_path/"a.py", tmp_path/"b.py"
    a.write_text("def f(x):\n    if x > 0: return x + 1\n    return x", encoding="utf8")
    b.write_text("def f(x): return x", encoding="utf8")
    monkeypatch.setattr(ast, "unparse", too_deep)
    assert main(["compare", str(a), str(b), "--function", "f", "--trace"]) == 1
    out = capsys.readouterr().out
    assert "if x > 0  ->  成立" in out and "return x + 1  ->" in out


def test_exhaustive_trace_large_hex_input(tmp_path, capsys):
    limit = getattr(sys, "get_int_max_str_digits", lambda: 0)()
    if not limit:
        pytest.skip("host has no decimal conversion limit")
    a, b = tmp_path/"a.py", tmp_path/"b.py"
    literal = "0x1" + "0"*limit
    a.write_text("def f(x): return " + literal, encoding="utf8")
    b.write_text("def f(x): return 0", encoding="utf8")
    args = ["compare", str(a), str(b), "--function", "f", "--trace",
            "--range", "x", "0", "0", "--exhaustive"]
    assert main(args) == 1
    assert "return " + literal in capsys.readouterr().out


@pytest.mark.parametrize("span", [b"01", bytearray(b"01"), memoryview(b"01"),
                                  {0: 0, 1: 1}, {0, 1}, range(10**25)])
def test_invalid_range_values_are_not_decoded_as_endpoints(span):
    a, b = "def f(x): return 0", "def f(x): return x == 1"
    r = compare(a, b, "f", ranges={"x": span})
    assert r.status == "UNSUPPORTED" and r.impact is None


@pytest.mark.parametrize("kwargs", [
    {"assumes": 1}, {"assumes": [None]}, {"assumes": {"x": 0}},
    {"assumes": b"x==0"}, {"expect_change": True},
])
def test_invalid_predicates_never_lead_to_a_verdict(kwargs):
    src = "def f(x): return x"
    r = compare(src, src, "f", **kwargs)
    assert r.status == "UNSUPPORTED" and r.calls == 0


def test_predicate_and_range_iterators_still_work():
    r = compare("def f(x): return x", "def f(x): return 0", "f",
                assumes=iter(["x > 0"]), ranges={"x": iter([0, 1])})
    assert r.verified and r.inputs == {"x": 1}
    assert r.impact.eligible == r.impact.changed == 1


@pytest.mark.parametrize("options", [[], ["--merge"], ["--expect-change", "True"]])
def test_contradictory_assumptions_do_not_look_like_a_verified_contract(tmp_path, capsys, options):
    src = tmp_path / "f.py"
    src.write_text("def f(x): return x", encoding="utf8")
    args = ["compare", str(src), str(src), "--function", "f",
            "--assume", "x > 0", "--assume", "x < 0", *options]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "UNSAT" in out and "没有输入" in out and "恰好" not in out


def test_literal_false_and_valid_disjunction_are_distinguished():
    src = "def f(x): return x"
    for condition, empty in [("False", True), ("0", True), ("x > 1 or x < -1", False)]:
        r = compare(src, src, "f", assumes=condition, expect_change="False")
        assert r.status == "UNSAT" and r.empty_domain_proven is empty
        assert r.calls == 1
