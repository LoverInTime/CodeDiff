"""Full-search scaling on equivalent integer programs; each trial has a wall deadline."""
import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path
from time import perf_counter

from codediff.differential import compare
from experiments.change_aware import STRATEGIES, cases

METHODS = ("basic", "phase2", "shared", "combined")
FIELDS = "n method trial status old_paths new_paths pairs calls states elapsed_ms".split()


def measure(n, method):
    case = next(c for c in cases([n]) if c.name == "late_refactor")
    start = perf_counter()
    r = compare(case.old, case.new, "f", timeout_ms=1000, **STRATEGIES[method])
    elapsed = (perf_counter() - start) * 1000
    if r.status == "UNSAT":
        expected_pairs = 2**n if method in ("shared", "combined") else 4**n
        assert r.old_paths == r.new_paths == 2**n and r.pairs == expected_pairs
        assert r.calls == (4**n if method == "basic" else 2**n)
    return dict(status=r.status, old_paths=r.old_paths, new_paths=r.new_paths,
                pairs=r.pairs, calls=r.calls, states=r.exploration.states, elapsed_ms=round(elapsed, 3))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", nargs=2, metavar=("N", "METHOD"))
    parser.add_argument("--output", type=Path, default=Path("experiments/scaling.csv"))
    parser.add_argument("--sizes", type=int, nargs="+", default=list(range(9)), choices=range(9))
    parser.add_argument("--methods", nargs="+", choices=METHODS, default=METHODS)
    parser.add_argument("--deadline", type=float, default=12)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.worker:
        n, method = args.worker
        measure(0, method)  # identical small warmup in every fresh process
        print(json.dumps(measure(int(n), method)))
        return
    if args.repeats < 1 or args.deadline <= 0:
        parser.error("positive repeats and deadline required")
    with args.output.open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, FIELDS)
        writer.writeheader()
        for n in args.sizes:
            for trial in range(args.repeats):
                i = trial % len(args.methods)
                for method in args.methods[i:] + args.methods[:i]:
                    command = [sys.executable, "-m", "experiments.scaling", "--worker", str(n), method]
                    try:
                        result = subprocess.run(command, capture_output=True, text=True, timeout=args.deadline, check=True)
                        row = json.loads(result.stdout)
                    except subprocess.TimeoutExpired:
                        row = {"status": "WALL_TIMEOUT"}  # no fabricated partial counters
                    writer.writerow(dict(n=n, method=method, trial=trial+1, **row))
                    out.flush()


if __name__ == "__main__":
    main()
