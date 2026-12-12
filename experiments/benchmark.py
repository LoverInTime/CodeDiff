"""Run from the project root: python -m experiments.benchmark"""
import argparse
import csv
import random
import sys
from pathlib import Path
from textwrap import indent
from time import perf_counter

from codediff.concrete_executor import evaluate, run
from codediff.differential import compare
from codediff.parser import assumption, parse

RANGE = 1000
SEED = 42
BUDGET = 1000
TIMEOUT_MS = 2000
STRATEGIES = (("basic", False, False), ("pruned", False, True),
              ("interval", True, False), ("combined", True, True))
COLUMNS = ("case strategy result elapsed_ms draws old_paths new_paths pairs smt_calls "
           "solve_ms states interval_pruned pair_skipped trial").split()

CORRELATED = """y = x
if x > 100:
    if x < 0:
        y = 0
    if x < 50:
        y = 1
    if x > 200:
        if x < 150:
            y = 2
return y"""

REASSIGNED = """y = max(x, 0)
if y < 0:
    return 3
if x >= 0:
    y = -2 * x - 1
    if y >= 0:
        return 7
else:
    y = min(x, -5)
y = -y
if y <= 0:
    return -1
return y"""


def cases():
    base = Path(__file__).resolve().parents[1] / "examples" / "overlap"
    yield ("overlap", *((base / f"{v}.py").read_text() for v in ("old", "new")),
           "overlap", ["a <= b", "c <= d"])
    for name, old, new in [
        ("arithmetic", "return x*x+x", "return x*x-x"),
        ("threshold", "return x <= 731", "return x < 731"),
        ("branch", "if x < 0: return -x\nreturn x", "if x < 0: return x\nreturn x"),
        ("nested", "if x > 500:\n    if x == 877: return 1\nreturn 0",
         "if x > 500:\n    if x == 877: return -1\nreturn 0"),
        ("refactor", "if x > 0: return x+x\nreturn -2*x",
         "if x > 0: return 2*x\nreturn -(x+x)"),
        ("correlated", CORRELATED, CORRELATED.replace("return y", "return y + 0")),
        ("reassigned", REASSIGNED, REASSIGNED.replace("return y", "return 0 + y")),
        ("reassigned_boundary", REASSIGNED, REASSIGNED.replace("return y", "return y + (x == -5)"))]:
        a, b = ["def f(x):\n" + indent(body, "    ") for body in (old, new)]
        yield name, a, b, "f", []


def benchmark(trial=1):
    for name, a, b, function, pre in cases():
        names = parse(a, function).names
        bounds = [f"{-RANGE} <= {x} <= {RANGE}" for x in names]
        constraints = pre + bounds
        start = perf_counter()
        left, right = parse(a, function), parse(b, function)
        tests = [assumption(p, names) for p in constraints]
        rng = random.Random(SEED)
        verdict = "MISS"
        for draws in range(1, BUDGET + 1):
            inputs = {x: rng.randint(-RANGE, RANGE) for x in names}
            if all(evaluate(t, inputs) for t in tests) and run(left, inputs) != run(right, inputs):
                verdict = "HIT"
                break
        yield (name, "random", verdict, round((perf_counter()-start)*1000, 3), draws,
               "", "", "", "", "", "", "", "", trial)
        offset = (trial - 1) % len(STRATEGIES)
        for label, interval, prune in STRATEGIES[offset:] + STRATEGIES[:offset]:
            start = perf_counter()
            r = compare(a, b, function, constraints, interval=interval, prune=prune, timeout_ms=TIMEOUT_MS)
            yield (name, label, r.status,
                   round((perf_counter()-start)*1000, 3), "", r.old_paths, r.new_paths,
                   r.pairs, r.calls, round(r.solve_ms, 3), r.exploration.states,
                   r.exploration.pruned_branches, r.skipped, trial)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=4)
    repeats = parser.parse_args().repeats
    if repeats < 1:
        parser.error("--repeats must be positive")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(COLUMNS)
    for trial in range(1, repeats + 1):
        writer.writerows(benchmark(trial))
