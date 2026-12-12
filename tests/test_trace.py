import ast
from pathlib import Path

from codediff.cli import main
from codediff.differential import compare


def test_trace_keeps_only_taken_statements_and_stops_at_return():
    old = """def f(x):
    if x:
        x = x + 1
        return x
    return 0"""
    new = old.replace("x + 1", "x + 2")
    result = compare(old, new, "f", ["x == 2"], interval=True, trace=True)
    assert result.verified
    assert [(s.lineno, v) for s, v in result.old_trace] == [(2, True), (3, 3), (4, 3)]
    assert [(s.lineno, v) for s, v in result.new_trace] == [(2, True), (3, 4), (4, 4)]
    assert isinstance(result.old_trace[-1][0], ast.Return)
    assert not compare(old, new, "f").old_trace


def test_shared_replay_and_empty_domain(capsys):
    base = Path(__file__).resolve().parents[1] / "examples" / "shared_score"
    args = ["compare", str(base / "old.py"), str(base / "new.py"), "--function", "qualifies",
            "--trace", "--shared-prefix", "--interval", "--assume", "score == 9", "--assume", "bonus == 1"]
    assert main(args) == 1
    text = capsys.readouterr().out
    assert text.count("if score < 0  ->  不成立") == 2
    assert text.count("total = total + 1  ->  10") == 2
    assert "return total >= 10  ->  True" in text
    assert "return total > 10  ->  False" in text
    assert main(args + ["--assume", "score < 0"]) == 0
    text = capsys.readouterr().out
    assert "没有输入" in text and "实际走过" not in text
