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
