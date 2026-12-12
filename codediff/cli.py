import argparse
import json
import sys
import tokenize

from .differential import MAX_TIMEOUT_MS, compare


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("必须为正数")
    return number


def printable(value):
    try:
        str(value)
    except ValueError:
        return hex(value)
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="codediff")
    command = parser.add_subparsers(dest="command", required=True).add_parser("compare")
    command.add_argument("old")
    command.add_argument("new")
    command.add_argument("--function", required=True)
    command.add_argument("--assume", action="append", default=[])
    command.add_argument("--max-paths", type=positive, default=256)
    command.add_argument("--max-pairs", type=positive, default=65536)
    command.add_argument("--timeout-ms", type=positive, default=2000)
    command.add_argument("--prune", action="store_true", help="跳过含互反分支条件的路径组合")
    command.add_argument("--interval", action="store_true", help="在符号执行期间用整数区间剪除不可达分支")
    command.add_argument("--shared-prefix", action="store_true", help="按公共前缀状态分组比较")
    command.add_argument("--resync", action="store_true", help="启用公共前缀共享并尝试直线后缀重同步")
    args = parser.parse_args(argv)
    if args.timeout_ms > MAX_TIMEOUT_MS:
        parser.error(f"--timeout-ms 最大值为 {MAX_TIMEOUT_MS}")
    try:
        with tokenize.open(args.old) as a, tokenize.open(args.new) as b:
            old, new = a.read(), b.read()
    except (OSError, UnicodeError, SyntaxError, LookupError) as exc:
        print(f"读取源文件失败: {exc}", file=sys.stderr)
        return 2
    report = compare(old, new, args.function, args.assume,
                     max_paths=args.max_paths, max_pairs=args.max_pairs,
                     timeout_ms=args.timeout_ms, prune=args.prune, interval=args.interval,
                     shared_prefix=args.shared_prefix, resync=args.resync)
    print(f"结果 {report.status}  {report.reason}".rstrip())
    print(f"路径 old={report.old_paths if report.old_paths is not None else '—'} "
          f"new={report.new_paths if report.new_paths is not None else '—'}  "
          f"已检查组合 {report.pairs}  跳过组合 {report.skipped}")
    print(f"创建状态 {report.exploration.states}  区间剪除分支 {report.exploration.pruned_branches}")
    if args.shared_prefix or args.resync:
        print(f"公共前缀 {report.prefix_length} 条  省去重复前缀执行 {report.prefix_steps} 次  "
              f"公共返回 {report.common_returns}  后缀重同步 {report.resynced}")
    print(f"SMT 调用 {report.calls}  求解耗时 {report.solve_ms:.3f} ms")
    if report.verified:
        print("反例输入", json.dumps({k: printable(v) for k, v in report.inputs.items()}, ensure_ascii=False))
        print(f"old = {printable(report.old_value)}  new = {printable(report.new_value)}  具体执行验证通过")
    return {"SAT": 1, "UNSAT": 0}.get(report.status, 2)
