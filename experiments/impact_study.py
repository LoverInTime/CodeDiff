"""Reproduce the merge benchmark and real-patch checks, without importing upstream code."""
import argparse
import ast
import csv
import json
from pathlib import Path
from time import perf_counter

from codediff.differential import compare
from codediff.parser import parse
from experiments.history_cases import verify
from experiments.screen_history import screen

ROOT = Path(__file__).resolve().parent
CASES = json.loads((ROOT / "patches.json").read_text(encoding="utf8"))
REVISION = "30507bbe41397065728167fb09aa820f9fce8dc7"
STRATEGIES = {"shared_prune": dict(shared_prefix=True, prune=True), "merge": dict(merge=True)}


def sample(folder):
    directory = ROOT.parent / "examples" / folder
    return [(directory / f"{k}.py").read_text(encoding="utf8").removesuffix("\n") for k in ("old", "new")]


def verify_patches(algorithms, sympy):
    for item in CASES:
        old, new = sample(item["folder"])
        verify(dict(item, old=old, new=new), sympy if item["folder"] == "sympy" else algorithms)
    print("Verified frozen snippets against direct parents:", len(CASES))


def rescreen(repo):
    data = screen(repo, REVISION, ["*.py"], finite=True)
    rows = []
    for c in data["candidates"]:
        def body(side):
            return [ast.dump(stmt) for stmt in parse(c[side], c["name"], finite=True).body]
        rows.append(dict(commit=c["commit"], parent=c["parent"], path=c["path"],
                         name=c["name"], body_changed=body("old") != body("new")))
    selected = {(r["commit"], r["path"], r["name"]) for r in rows if r["body_changed"]}
    expected = {(i["commit"], i["path"], i["name"]) for i in CASES if i["folder"] != "sympy"}
    assert selected == expected, selected
    summary = dict(revision=REVISION, stats=data["stats"], accepted=rows)
    (ROOT / "impact_screening.json").write_bytes((json.dumps(summary, indent=2)+"\n").encode())


def scenarios():
    for item in CASES:
        folder = item["folder"]
        opts = {"merge": True}
        if folder == "euler":
            opts = {"exhaustive": True, "ranges": {"n": (1, 20000)}}
        elif folder == "sympy":
            opts = {"ranges": {"fc": (0, 1000000), "q": (0, 14), "pl": (7, 7)}}
        yield folder, folder, item["name"], opts, "SAT" if "ranges" in opts else "UNSAT"
    yield "shipping", "shipping", "shipping", {"ranges": {"amount": (0, 1000000), "member": (0, 1)}}, "SAT"
    for condition, status in [("q == 0", "SAT"), ("q == 0 or q == pl", "UNSAT")]:
        yield "sympy", condition, "_test_pl", dict(assumes=["pl > 0"], expect_change=condition), status


def findings():
    for folder, case, name, opts, expected in scenarios():
        r = compare(*sample(folder), name, **opts)
        if r.status != expected or (expected == "SAT" and not r.verified):
            raise AssertionError((case, r.status, r.reason))
        t = r.impact
        yield dict(case=case, status=r.status, verified_witness=r.verified,
                   witness=json.dumps(r.inputs), old=r.old_value, new=r.new_value,
                   calls=r.calls, total=t.total if t else None, changed=t.changed if t else None,
                   regions=len(t.regions) if t else None, first_regions=t.regions[:2] if t else None)


def programs(n, edit):
    params = ", ".join(f"x{i}" for i in range(n))
    head = f"def f({params}):\n    y = x0\n"
    body = "".join(f"    if x{i} > 0: y = y + {2**i}\n" for i in range(n))
    old = head + body + "    return y+y"
    if edit == "first":
        return old, old.replace("y = x0", "y = 0+x0")
    if edit == "last":
        return old, old.replace("y+y", "2*y")
    return old, old


def scaling():
    for edit in ("identical", "first", "last"):
        for n in (1, 4, 6, 8, 12, 16, 32, 64):
            sources = programs(n, edit)
            methods = list(STRATEGIES)
            for trial in range(6):  # discard trial 0 and alternate order
                methods.reverse()
                for method in methods:
                    start = perf_counter()
                    r = compare(*sources, "f", **STRATEGIES[method])
                    elapsed = (perf_counter() - start)*1000
                    expected = "INCOMPLETE" if n > 8 and method == "shared_prune" else "UNSAT"
                    if r.status != expected:
                        raise AssertionError((method, n, r.status, r.reason))
                    if trial:
                        yield dict(edit=edit, n=n, method=method, trial=trial, status=r.status,
                                   statements=r.exploration.statements, old_paths=r.old_paths,
                                   pairs=r.pairs, calls=r.calls, nodes=r.formula_nodes,
                                   elapsed_ms=round(elapsed, 4))


def write(name, rows):
    rows = list(rows)
    with (ROOT / name).open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", nargs=2, metavar=("ALGORITHMS_BARE", "SYMPY_BARE"))
    parser.add_argument("--screen", type=Path, help="TheAlgorithms/Python bare clone")
    args = parser.parse_args()
    if args.verify:
        verify_patches(*args.verify)
    if args.screen:
        rescreen(args.screen)
    if not (args.verify or args.screen):
        write("impact_results.csv", findings())
        write("merge_trials.csv", scaling())
