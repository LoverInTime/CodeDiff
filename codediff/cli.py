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


def show_trace(label, steps, source):
    print(f"\n{label}实际走过的代码")
    for stmt, value in steps:
        is_guard = isinstance(stmt, ast.If)
        node = stmt.test if is_guard else stmt
        try:
            text = ast.unparse(node)
        except (RecursionError, ValueError):
            # Deep expressions and large hexadecimal constants can be valid
            # even when the host cannot unparse them as Python source.
            text = ast.get_source_segment(source, node) or "<见源码>"
        if is_guard:
            text = "if " + text
            result = "成立" if value else "不成立"
        else:
            result = printable(value)
        print(f"  第 {stmt.lineno:>2} 行  {text}  ->  {result}")


def show_impact(result, exhaustive):
    unit = "逐点枚举输入" if exhaustive else "已检查区块"
    print(f"{unit} {result.examined}  总输入 {printable(result.total)}  "
          f"满足条件 {printable(result.eligible)}  结果改变 {printable(result.changed)}  "
          f"结果相同 {printable(result.eligible - result.changed)}")
    for box in result.regions[:12]:
        parts = [f"{k} = {printable(lo)}" if lo == hi else f"{k} ∈ [{printable(lo)}, {printable(hi)}]"
                 for k, (lo, hi) in zip(result.names, box)]
        print("  受影响  " + "，".join(parts))
    if len(result.regions) > 12:
        print(f"  仅显示前 12 个区块，共 {len(result.regions)} 个。完整列表见 Python API 的 report.impact.regions")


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
    command.add_argument("--merge", action="store_true", help="分支合流后构造一个返回表达式，不枚举路径对")
    command.add_argument("--expect-change", help="验证两版返回值不同当且仅当该输入条件成立，隐含 --merge")
    command.add_argument("--range", nargs=3, action="append", metavar=("参数", "下界", "上界"),
                         help="为每个参数指定闭区间，统计受影响的输入，默认使用合并公式")
    command.add_argument("--max-checks", type=positive, default=1024, help="影响统计的 SMT 查询上限（含除数检查）")
    command.add_argument("--exhaustive", action="store_true", help="在 --range 内逐点解释，允许常量真除法")
    command.add_argument("--max-points", type=positive, default=100000, help="逐点枚举的输入总量上限")
    args = parser.parse_args(argv)
    if args.expect_change is not None:
        if args.range:
            parser.error("--expect-change 与 --range 不能同时使用，请用 --assume 限制输入")
        args.merge = True
    if args.exhaustive and (not args.range or args.merge):
        parser.error("--exhaustive 需要 --range 且不能和 --merge 一起使用")
    if (args.range or args.merge) and (args.interval or args.prune or args.shared_prefix or args.resync):
        parser.error("--range 和 --merge 不能搭配路径枚举专用开关")
    ranges = {} if args.range else None
    for name, lo, hi in args.range or ():
        if name in ranges:
            parser.error(f"参数 {name} 的范围重复")
        try:
            ranges[name] = int(lo), int(hi)
        except ValueError:
            parser.error("范围上下界必须是整数")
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
                     shared_prefix=args.shared_prefix, resync=args.resync, trace=args.trace,
                     merge=args.merge, ranges=ranges, exhaustive=args.exhaustive,
                     max_points=args.max_points, max_checks=args.max_checks, expect_change=args.expect_change)
    messages = {
        "SAT": "找到一组输入，两个版本的返回值不同。",
        "UNSAT": "在给定输入条件和支持的语义下，两个版本的返回值相同。",
        "UNKNOWN": "求解器无法判断两个版本是否等价。",
        "UNSUPPORTED": "这段代码或输入条件超出了支持范围。",
        "INCOMPLETE": "分析未完成，无法判断两个版本是否等价。",
    }
    message = messages[report.status]
    if args.expect_change is not None:
        message = {
            "SAT": "预测会变，实际没变。" if report.expected_change else "预测不变，实际变了。",
            "UNSAT": "在给定前提下，实际发生变化的输入恰好满足指定条件。",
            "UNKNOWN": "求解器未能确定影响条件是否准确。",
            "INCOMPLETE": "未完成影响条件验证。",
        }.get(report.status, message)
    if report.impact is not None:
        message = "在指定范围内，" + message
    if report.empty_domain_proven:
        message = "没有输入能同时满足这些条件。请检查 --assume。"
    print(f"{report.status}  {message}")
    if report.reason and not report.empty_domain_proven:
        print(report.reason)
    if report.impact is not None:
        show_impact(report.impact, args.exhaustive)
    if report.verified:
        print("反例输入", json.dumps({k: printable(v) for k, v in report.inputs.items()}, ensure_ascii=False))
        print(f"旧版返回 {printable(report.old_value)}  新版返回 {printable(report.new_value)}  具体执行验证通过")
        if args.trace:
            show_trace("旧版", report.old_trace, old)
            show_trace("新版", report.new_trace, new)
    if report.status == "UNSUPPORTED":
        return 2
    if args.range or args.merge:
        if not args.exhaustive:
            print(f"合并公式节点 {report.formula_nodes}  处理语句 {report.exploration.statements}  无需枚举路径对")
    else:
        print(f"\n完整路径  旧版 {report.old_paths if report.old_paths is not None else '—'}  "
              f"新版 {report.new_paths if report.new_paths is not None else '—'}  "
              f"访问路径对 {report.pairs}  其中跳过求解 {report.skipped}")
        print(f"创建状态 {report.exploration.states}  区间剪除分支 {report.exploration.pruned_branches}")
    if args.shared_prefix or args.resync:
        print(f"公共前缀 {report.prefix_length} 条  省去重复前缀执行 {report.prefix_steps} 次  "
              f"公共返回 {report.common_returns}  后缀重同步 {report.resynced}")
    print(f"SMT 调用 {report.calls}  求解耗时 {report.solve_ms:.3f} ms")
    return {"SAT": 1, "UNSAT": 0}.get(report.status, 2)
