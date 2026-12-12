"""Verify or analyze the frozen function excerpts. Never import upstream code."""
import argparse
import ast
import csv
import json
import subprocess
from pathlib import Path
from time import perf_counter

from codediff.differential import compare
from codediff.shared import matching_length
from experiments.change_aware import STRATEGIES

ROOT = Path(__file__).resolve().parent


def verify(item, repo):
    def git(*args):
        return subprocess.check_output(["git", "--git-dir", str(repo), *args])
    assert git("rev-parse", item["commit"]+"^").decode().strip() == item["parent"]
    for key, revision in (("old", "parent"), ("new", "commit")):
        blob = git("show", item[revision] + ":" + item["path"]).decode("utf-8-sig")
        funcs = [n for n in ast.parse(blob).body if isinstance(n, ast.FunctionDef) and n.name == item["name"]]
        assert len(funcs) == 1 and not funcs[0].decorator_list
        assert ast.get_source_segment(blob, funcs[0]) == item[key]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", nargs=2, metavar=("REPOSITORY", "BARE_CLONE"))
    args = parser.parse_args()
    items = json.loads((ROOT / "history_cases.json").read_text(encoding="utf-8"))
    if args.verify:
        repo, clone = args.verify
        selected = [i for i in items if i["repository"] == repo]
        assert selected
        for item in selected:
            verify(item, clone)
        print("Verified function pairs:", len(selected))
        return
    rows = []
    for i, item in enumerate(items):
        a, b, name = item["old"], item["new"], item["name"]
        left, right = [ast.parse(s).body[0].body for s in (a, b)]
        prefix = matching_length(left, right)
        methods = ["basic", "phase2", "shared", "combined"]
        for trial in range(4):  # first round warms all strategies
            for method in methods[trial:] + methods[:trial]:
                start = perf_counter()
                r = compare(a, b, name, **STRATEGIES[method])
                elapsed = (perf_counter() - start)*1000
                if trial:
                    rows.append(dict(sample=i+1, method=method, trial=trial, status=r.status, reason=r.reason,
                                     prefix=prefix, old_stmts=len(left), new_stmts=len(right),
                                     old_paths=r.old_paths, new_paths=r.new_paths, pairs=r.pairs, calls=r.calls,
                                     elapsed_ms=round(elapsed, 4)))
    with (ROOT / "history_results.csv").open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
