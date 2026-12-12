from itertools import groupby

from experiments.benchmark import COLUMNS, benchmark


def test_benchmark_strategies_agree():
    rows = list(benchmark())
    assert len(rows) == 45 and all(len(row) == len(COLUMNS) for row in rows)
    for case, group in groupby(rows, key=lambda row: row[0]):
        random_row, basic, pruned, interval, combined = group
        expected = "UNSAT" if case in {"refactor", "correlated", "reassigned"} else "SAT"
        assert all(row[2] == expected for row in (basic, pruned, interval, combined))
        assert pruned[8] <= basic[8] and combined[8] <= interval[8]
        if expected == "UNSAT":
            assert random_row[2] == "MISS"
        if case.startswith(("correlated", "reassigned")):
            assert interval[5] < basic[5] and interval[10] < basic[10]
            assert interval[11] > 0
