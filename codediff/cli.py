import argparse
import ast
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


def show_trace(label, steps):
    print(f"\n{label}实际走过的代码")
    for stmt, value in steps:
        if isinstance(stmt, ast.If):
            text = "if " + ast.unparse(stmt.test)
            result = "成立" if value else "不成立"
        else:
            text = ast.unparse(stmt)
            result = printable(value)
        print(f"  第 {stmt.lineno:>2} 行  {text}  ->  {result}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="codediff", description="找出让两个 Python 函数返回不同结果的整数输入。")
    command = parser.add_subparsers(dest="command", required=True).add_parser(
        "compare", help="比较两个文件里的同名函数",
        epilog='示例  codediff compare old.py new.py --function f --assume "x >= 0" --trace')
    command.add_argument("old", help="旧版 Python 文件")
    command.add_argument("new", help="新版 Python 文件")
    command.add_argument("--function", required=True, help="要比较的函数名")
    command.add_argument("--assume", action="append", default=[], help="输入必须满足的条件，可重复指定")
    command.add_argument("--trace", action="store_true", help="找到反例后显示两版实际走过的代码和每步结果")
    command.add_argument("--max-paths", type=positive, default=256, help="每个版本最多保留多少条路径，默认 256")
    command.add_argument("--max-pairs", type=positive, default=65536, help="最多检查多少对路径，默认 65536")
    command.add_argument("--timeout-ms", type=positive, default=2000, help="单次求解时限，默认 2000 毫秒")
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
                     shared_prefix=args.shared_prefix, resync=args.resync, trace=args.trace)
    messages = {
        "SAT": "找到一组输入，两个版本的返回值不同。",
        "UNSAT": "在给定输入条件和支持的语义下，两个版本的返回值相同。",
        "UNKNOWN": "求解器无法判断两个版本是否等价。",
        "UNSUPPORTED": "这段代码或输入条件超出了支持范围。",
        "INCOMPLETE": "分析未完成，无法判断两个版本是否等价。",
    }
    message = messages[report.status]
    if report.old_paths == report.new_paths == 0:
        message = "没有输入能同时满足这些条件。请检查 --assume。"
    print(f"{report.status}  {message}")
    if report.reason and report.old_paths != 0:
        print(report.reason)
    if report.verified:
        print("反例输入", json.dumps({k: printable(v) for k, v in report.inputs.items()}, ensure_ascii=False))
        print(f"旧版返回 {printable(report.old_value)}  新版返回 {printable(report.new_value)}  具体执行验证通过")
        if args.trace:
            show_trace("旧版", report.old_trace)
            show_trace("新版", report.new_trace)
    if report.status == "UNSUPPORTED":
        return 2
    print(f"\n完整路径  旧版 {report.old_paths if report.old_paths is not None else '—'}  "
          f"新版 {report.new_paths if report.new_paths is not None else '—'}  "
          f"访问路径对 {report.pairs}  其中跳过求解 {report.skipped}")
    print(f"创建状态 {report.exploration.states}  区间剪除分支 {report.exploration.pruned_branches}")
    if args.shared_prefix or args.resync:
        print(f"公共前缀 {report.prefix_length} 条  省去重复前缀执行 {report.prefix_steps} 次  "
              f"公共返回 {report.common_returns}  后缀重同步 {report.resynced}")
    print(f"SMT 调用 {report.calls}  求解耗时 {report.solve_ms:.3f} ms")
    return {"SAT": 1, "UNSAT": 0}.get(report.status, 2)
