"""Read Git objects as data. Screen same-path edits to top-level library functions."""
import argparse
import ast
import collections
import json
import subprocess
from functools import lru_cache
from pathlib import Path

from codediff.parser import Unsupported, parse


def screen(repo, revision, paths, include_text=False, *, finite=False):
    def git(*args):
        return subprocess.check_output(["git", "--git-dir", str(repo), *args])
    log = git("log", "--no-merges", "--no-renames", "--raw", "--no-abbrev",
              "--format=commit %H %P", revision, "--", *paths).decode()
    stats = collections.Counter()
    accepted = []
    rejected_examples = []
    proc = subprocess.Popen(["git", "--git-dir", str(repo), "cat-file", "--batch"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    @lru_cache(maxsize=256)
    def functions(blob):
        proc.stdin.write((blob + "\n").encode())
        proc.stdin.flush()
        size = int(proc.stdout.readline().split()[-1])
        raw = proc.stdout.read(size)
        proc.stdout.read(1)
        try:
            source = raw.decode("utf-8-sig")
            tree = ast.parse(source)
        except (SyntaxError, UnicodeError):
            return {}
        names = collections.Counter(n.name for n in tree.body if isinstance(n, ast.FunctionDef))
        lines = source.encode("utf-8").splitlines(keepends=True)
        result = {}
        for n in tree.body:
            if isinstance(n, ast.FunctionDef) and names[n.name] == 1 and not n.decorator_list:
                # Top-level functions start at column zero. AST offsets are UTF-8 bytes.
                code = b"".join(lines[n.lineno-1:n.end_lineno-1]) + lines[n.end_lineno-1][:n.end_col_offset]
                result[n.name] = code.decode("utf-8")
        return result

    @lru_cache(maxsize=2048)
    def structure(source):
        return ast.dump(ast.parse(source))

    try:
        for line in log.splitlines():
            if line.startswith("commit "):
                commit, *parents = line.split()[1:]
            elif line.startswith(":"):
                meta, path = line.split("\t", 1)
                _, _, old, new, status = meta.split()
                if status != "M" or len(parents) != 1:
                    continue
                stats["modified_files"] += 1
                a, b = functions(old), functions(new)
                for name in sorted(a.keys() & b.keys()):
                    left, right = a[name], b[name]
                    if left == right:
                        continue
                    structural = structure(left) != structure(right)
                    if not structural and not include_text:
                        continue
                    stats["changed_function_pairs"] += 1
                    try:
                        p, q = (parse(s, name, finite=finite) for s in (left, right))
                        if p.names != q.names:
                            raise Unsupported("signature")
                    except Unsupported as exc:
                        stats["rejected"] += 1
                        if len(rejected_examples) < 5:
                            rejected_examples.append(dict(commit=commit, path=path, name=name, reason=str(exc)))
                        continue
                    accepted.append(dict(commit=commit, parent=parents[0], path=path, name=name,
                                         structural=structural, old=left, new=right))
    finally:
        proc.stdin.close()
        proc.wait()
    return dict(stats=dict(stats), rejected_examples=rejected_examples, candidates=accepted)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("bare_repo", type=Path)
    parser.add_argument("revision")
    parser.add_argument("paths", nargs="*", default=["algorithms/**/*.py"])
    parser.add_argument("--include-text", action="store_true")
    parser.add_argument("--finite", action="store_true")
    args = parser.parse_args()
    print(json.dumps(screen(args.bare_repo, args.revision, args.paths, args.include_text,
                            finite=args.finite), ensure_ascii=True, indent=2))
