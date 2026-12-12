"""Scalable paired benchmark. Run python -m experiments.change_aware --help."""
import argparse
import ast
import csv
import sys
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from time import perf_counter

from codediff.differential import compare


@dataclass(frozen=True)
class Case:
    name: str
    arity: int
    old: str
    new: str
    expected: str


def cases(sizes, padding=1):
    def pair(name, n, left, right, result):
        names = ", ".join(f"x{i}" for i in range(n))
        def source(body):
            return f"def f({names}):\n" + "".join(f"    {s}\n" for s in body)
        return Case(name, n, source(left), source(right), result)

    for n in sizes:
        init = ["y = 0"] + ["y = y + 1"] * padding
        branches = [f"if x{i} > 0: y = y + {2**i}" for i in range(n)]
        common = init + branches
        yield pair("late_change", n, common + ["return y"], common + ["return y+1"], "SAT")
        yield pair("late_refactor", n, common + ["return y+y"], common + ["return 2*y"], "UNSAT")
    for count in (0, 8, 32):
        common = ["y = 0", "if x0 > 0: y = 1"] + ["y = y+1"] * count
        yield pair(f"linear_padding_{count}", 1, common + ["return y+y"], common + ["return 2*y"], "UNSAT")
    n = max(sizes)
    branches = [f"if x{i} > 0: y = y + {2**i}" for i in range(n)]
    suffix = branches + ["return y"]
    yield pair("early_change", n, ["y = 0", "y = x0"] + suffix,
               ["y = 0", "y = x0+1"] + suffix, "SAT")
    prefix = ["y = 0", "if x0 < 0: return 0"] + branches
    yield pair("early_return", n, prefix + ["return y+y"], prefix + ["return 2*y"], "UNSAT")
    yield pair("overwritten", 1, ["t = x0", "y = t+1", "t = t+7", "y = 0", "return y"],
               ["t = x0", "y = t+2", "t = t-1", "y = 0", "return y"], "UNSAT")
    yield pair("no_prefix", n, ["y = 0"] + suffix, ["y = 1"] + suffix, "SAT")


STRATEGIES = {"basic": {}, "shared": {"shared_prefix": True}, "resync": {"resync": True},
              "phase2": {"interval": True, "prune": True},
              "combined": {"interval": True, "prune": True, "resync": True}}


def measure(case, strategy):
    start = perf_counter()
    r = compare(case.old, case.new, "f", **STRATEGIES[strategy])
    elapsed = (perf_counter() - start) * 1000
    if r.status != case.expected or (r.status == "SAT" and not r.verified):
        raise RuntimeError(f"{case.name}: {strategy} returned {r.status}: {r.reason}")
    old_ifs = sum(isinstance(node, ast.If) for node in ast.walk(ast.parse(case.old)))
    return dict(case=case.name, arity=case.arity, old_ifs=old_ifs, strategy=strategy, status=r.status,
                prefix=r.prefix_length, states=r.exploration.states, statements=r.exploration.statements,
                saved_prefix_steps=r.prefix_steps, old_paths=r.old_paths, new_paths=r.new_paths,
                pairs=r.pairs, calls=r.calls, resynced=r.resynced, elapsed_ms=round(elapsed, 4))


def experiment(sizes, padding, repeats):
    raw, summary = [], []
    for case in cases(sizes, padding):
        strategies = list(STRATEGIES)
        for strategy in strategies:
            measure(case, strategy)  # per-case, per-strategy warmup
        batch = []
        for trial in range(repeats):
            i = trial % len(strategies)
            rows = [measure(case, s) for s in strategies[i:] + strategies[:i]]
            shared = next(row for row in rows if row["strategy"] == "shared")
            combined = next(row for row in rows if row["strategy"] == "combined")
            duplicates = {"basic": shared["saved_prefix_steps"], "phase2": combined["saved_prefix_steps"]}
            for row in rows:
                row["duplicate_prefix_steps"] = duplicates.get(row["strategy"], 0)
                batch.append(dict(row, trial=trial+1))
        raw.extend(batch)
        for strategy in strategies:
            samples = [row for row in batch if row["strategy"] == strategy]
            row = samples[0].copy()
            del row["trial"]
            row["elapsed_ms"] = round(median(s["elapsed_ms"] for s in samples), 4)
            summary.append(row)
    return raw, summary


def write_csv(stream, rows):
    writer = csv.DictWriter(stream, rows[0].keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    parser.add_argument("--padding", type=int, default=1, help="common straight-line assignments")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--output-dir", type=Path, help="save raw trials and summary CSVs")
    args = parser.parse_args()
    if not all(1 <= n <= 7 for n in args.sizes) or args.repeats < 1 or args.padding < 0:
        parser.error("use 1..7 branches, nonnegative padding and positive repeats")
    raw, summary = experiment(args.sizes, args.padding, args.repeats)
    if args.output_dir:
        args.output_dir.mkdir(exist_ok=True, parents=True)
        for name, rows in (("change_trials.csv", raw), ("change_summary.csv", summary)):
            with (args.output_dir / name).open("w", newline="", encoding="utf-8") as stream:
                write_csv(stream, rows)
    write_csv(sys.stdout, summary)


if __name__ == "__main__":
    main()
