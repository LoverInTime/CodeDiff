"""Differential check of generated functions on CPython. Only accepts numeric seeds."""
import argparse
import csv
import itertools
import random
import sys
from pathlib import Path
from textwrap import indent

from codediff.concrete_executor import run
from codediff.differential import compare
from codediff.parser import assumption, parse
from experiments.change_aware import STRATEGIES

METHODS = {**STRATEGIES, "interval": {"interval": True}, "prune": {"prune": True}}
ATOMS = ("x", "y", "-x", "True", "False", "-2", "0", "3")
PREDICATES = ("x <= y or x == -2", "not (x == y and x != 0)", "min(x,y) <= 1",
              "-2 <= x < y <= 3", "(x and y) != 2", "x*y >= -3", "0 <= x and y <= 1")


def expression(rng, depth):
    if depth == 0:
        return rng.choice(ATOMS)
    a, b = (expression(rng, depth-1) for _ in range(2))
    template = rng.choice(("({}+{})", "({}-{})", "({}*{})", "min({},{})", "max({},{})",
                           "({} and {})", "({} or {})", "({} <= y != {})", "({} > {})"))
    return template.format(a, b)


def generated(seed):
    rng = random.Random(seed)
    value = expression(rng, 2)
    lines = ["v = " + value]
    for _ in range(rng.randint(1, 3)):
        cond = rng.choice(("x < y", "v != 0", "x >= 1", "y and x", "not v"))
        inner = expression(rng, 1)
        code = rng.choice((f"if {cond}:\n    v = {inner}",
                           f"if {cond}:\n    if v < x: return {inner}\nelse: v = y",
                           f"if {cond}: return v\nv = max(v, {inner})",
                           f"v = min(v, {inner})"))
        lines.append(code)
    old, new = lines.copy(), lines.copy()
    kind = seed % 6
    if kind == 0:
        new.append("v = v+0")
    elif kind == 1:
        new.append(f"v = v + (x == {rng.randint(-3,3)})")
    elif kind in (2, 3):
        where = rng.randrange(len(lines))
        new[where] = "v = " + expression(rng, 2)
        if kind == 3:
            old.append("v = y")
            new.append("v = y")
    elif kind == 4:
        old.extend(["w = v+x", "return w"])
        new.extend(["w = v-x", "return w"])
    old.append("return v")
    new.append("return v")
    sources = ["def f(x, y):\n" + indent("\n".join(body), "    ") for body in (old, new)]
    return sources, rng.choice(PREDICATES)


def check(seed, *, impact=False):
    if sys.implementation.name != "cpython":
        raise RuntimeError("This oracle requires CPython")
    sources, predicate = generated(seed)
    programs = [parse(src, "f") for src in sources]
    assumption(predicate, ("x", "y"))
    # No file, URL, command-line source or corpus sample enters this namespace.
    native = []
    for src in [*sources, "def f(x,y): return " + predicate]:
        namespace = {"__builtins__": {"min": min, "max": max}}
        exec(compile(src, "<trusted generator>", "exec"), namespace)
        native.append(namespace["f"])
    admissible = 0
    witnesses = {}
    for x, y in itertools.product(range(-3, 4), repeat=2):
        a, b = (f(x, y) for f in native[:2])
        for program, expected in zip(programs, (a, b)):
            actual = run(program, dict(x=x, y=y))
            assert type(actual) is type(expected) and actual == expected, (seed, x, y)
        if native[2](x, y):
            admissible += 1
            if a != b:
                witnesses[x, y] = (a, b)
    expected = "SAT" if witnesses else "UNSAT"
    row = dict(seed=seed, mutation=seed%6, domain=49, admissible=admissible,
               witnesses=len(witnesses), expected=expected)
    methods = METHODS
    if impact:
        methods = {**METHODS, "merge": {"merge": True}}
        bounds = {"x": (-3, 3), "y": (-3, 3)}
        r = compare(*sources, "f", [predicate], ranges=bounds)
        assert r.status == expected and r.impact is not None, (seed, r.reason)
        region_points = [p for box in r.impact.regions
                         for p in itertools.product(*(range(lo, hi+1) for lo, hi in box))]
        assert sorted(region_points) == sorted(witnesses), seed
        assert r.impact.eligible == admissible and r.impact.changed == len(witnesses)
        if witnesses:
            assert r.verified and (r.inputs["x"], r.inputs["y"]) in witnesses
        row.update(impact_count=r.impact.changed, boxes=len(r.impact.regions),
                   checks=r.calls, exact_set=True)
    for method, opts in methods.items():
        r = compare(*sources, "f", ["-3 <= x <= 3", "-3 <= y <= 3", predicate], **opts)
        assert r.status == expected, (seed, method, r.status, expected, sources)
        if witnesses:
            a, b = witnesses[r.inputs["x"], r.inputs["y"]]
            assert r.verified and (a, b) == (r.old_value, r.new_value)
            assert (type(a), type(b)) == (type(r.old_value), type(r.new_value))
        row[method] = r.status
    return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=256)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--impact", action="store_true", help="also compare the exact changed set and merged engine")
    args = parser.parse_args()
    output = args.output or Path("experiments/impact_oracle.csv" if args.impact else "experiments/oracle.csv")
    with output.open("w", encoding="utf-8", newline="") as out:
        writer = None
        for seed in range(41000, 41000 + args.count):
            row = check(seed, impact=args.impact)
            if writer is None:
                writer = csv.DictWriter(out, row.keys(), lineterminator="\n" if args.impact else "\r\n")
                writer.writeheader()
            writer.writerow(row)
