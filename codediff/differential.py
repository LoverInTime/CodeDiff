"""Compare two validated functions by path pairing or a merged formula."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from time import perf_counter

import z3

from .concrete_executor import evaluate, run
from .expression import symbolic
from .impact import Impact, Undecided, checked_box, measure
from .interval import initial_bounds
from .merge import dag_size, merged_output
from .parser import Incomplete, Unsupported, assumption, parse
from .shared import groups
from .symbolic_executor import ExplorationStats

MAX_TIMEOUT_MS = 2**32 - 1  # Z3's timeout parameter is an unsigned 32-bit integer.

@dataclass
class Report:
    status: str = "INCOMPLETE"
    reason: str = ""
    old_paths: int | None = None
    new_paths: int | None = None
    pairs: int = 0
    skipped: int = 0
    calls: int = 0
    solve_ms: float = 0.0
    inputs: dict | None = None
    old_value: int | bool | float | None = None
    new_value: int | bool | float | None = None
    verified: bool = False
    exploration: ExplorationStats = field(default_factory=ExplorationStats)
    prefix_length: int = 0
    prefix_steps: int = 0
    common_returns: int = 0
    resynced: int = 0
    old_trace: list = field(default_factory=list)
    new_trace: list = field(default_factory=list)
    formula_nodes: int = 0
    impact: Impact | None = None
    expected_change: bool | None = None
    empty_domain_proven: bool = False


def _no_witness(report, inputs, assumptions):
    """Explain vacuous results when a cheap check proves the domain empty."""
    if assumptions and initial_bounds(inputs, assumptions) is None:
        report.empty_domain_proven = True
        report.reason = "前置条件矛盾，输入域为空"
    report.status = "UNSAT"
    return report


def _verify(report, witness, left, right, assumptions, trace, expected=None):
    old_steps, new_steps = ([], []) if trace else (None, None)
    a = run(left, witness, old_steps)
    b = run(right, witness, new_steps)
    predicted = bool(evaluate(expected, witness)) if expected is not None else False
    if a is None or b is None or (a != b) == predicted or not all(evaluate(n, witness) for n in assumptions):
        raise Incomplete("模型未通过具体解释器验证")
    if expected is not None:
        report.expected_change = predicted
    report.status, report.verified = "SAT", True
    if trace:
        report.old_trace, report.new_trace = old_steps, new_steps
    report.inputs, report.old_value, report.new_value = witness, a, b
    return report


def _solve(query, report, timeout_ms):
    solver = z3.Solver()
    solver.set(timeout=timeout_ms)
    solver.add(*query)
    report.calls += 1
    start = perf_counter()
    verdict = solver.check()
    report.solve_ms += (perf_counter() - start) * 1000
    if verdict == z3.unknown:
        raise Undecided(solver.reason_unknown() or "求解器返回 unknown")
    return solver.model() if verdict == z3.sat else None


def _formulas(left, right, inputs, allowed, expected, box, report, timeout_ms):
    hazards = []
    a, b = (merged_output(p, inputs, report.exploration, hazards) for p in (left, right))
    if hazards:
        safety = [allowed, z3.Or(*hazards)]
        if box:
            for x, (lo, hi) in zip(inputs.values(), box):
                safety.extend([x >= lo, x <= hi])
        if _solve(safety, report, timeout_ms) is not None:
            raise Unsupported("无法排除可达表达式中的零除数，请检查取模条件")
    difference = a != b
    if expected is not None:
        difference = z3.Xor(difference, symbolic(expected, inputs) != 0)
    report.formula_nodes = dag_size(z3.And(allowed, difference))
    return allowed, difference


def compare(old, new, function, assumes=(), *, max_paths=256, max_pairs=65536,
            timeout_ms=2000, prune=False, interval=False, shared_prefix=False, resync=False,
            trace=False, merge=False, ranges=None, exhaustive=False,
            max_checks=1024, max_points=100000, expect_change=None):
    if expect_change is not None:
        if ranges is not None:
            raise ValueError("影响条件验证用 --assume 限制输入，不能同时统计 --range")
        merge = True
    if any(type(v) is not int or v < 1 for v in (max_paths, max_pairs, max_checks, max_points)):
        raise ValueError("资源上限必须为正整数")
    if exhaustive and (ranges is None or merge):
        raise ValueError("枚举需要有限输入范围，不能与合并模式同时指定")
    if (merge or ranges is not None) and (interval or shared_prefix or resync or prune):
        raise ValueError("路径枚举专用的剪枝和共享开关不能用于公式合并或影响统计")
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= MAX_TIMEOUT_MS:
        raise ValueError(f"timeout_ms 必须是 1 至 {MAX_TIMEOUT_MS} 的整数")
    report = Report()
    try:
        merging = merge or (ranges is not None and not exhaustive)
        left, right = (parse(s, function, finite=exhaustive, variable_mod=merging) for s in (old, new))
        if left.names != right.names:
            raise Unsupported("两侧的参数名称或顺序不一致")
        inputs = {name: z3.Int(name) for name in left.names}
        # A single predicate is one expression, never a sequence of characters.
        if isinstance(assumes, str):
            assumes = (assumes,)
        elif (not isinstance(assumes, Iterable)
              or isinstance(assumes, (Mapping, bytes, bytearray, memoryview))):
            raise Unsupported("前置条件需要字符串或由条件字符串组成的列表")
        assumptions = [assumption(s, inputs) for s in assumes]
        expected = assumption(expect_change, inputs) if expect_change is not None else None
        if merge or ranges is not None:
            box = checked_box(left.names, ranges) if ranges is not None else None
            formulas = None
            if not exhaustive:
                allowed = z3.And(*[symbolic(node, inputs) != 0 for node in assumptions])
                formulas = _formulas(left, right, inputs, allowed, expected, box, report, timeout_ms)
            if ranges is not None:
                impact = measure(left, right, assumptions, inputs, box, formulas, report,
                                 timeout_ms=timeout_ms, max_checks=max_checks, max_points=max_points)
                if impact.changed:
                    witness = {k: span[0] for k, span in zip(left.names, impact.regions[0])}
                    _verify(report, witness, left, right, assumptions, trace)
                else:
                    report.status = "UNSAT"
                    report.empty_domain_proven = not impact.eligible
                report.impact = impact
                return report
            model = _solve(formulas, report, timeout_ms)
            if model is None:
                return _no_witness(report, inputs, assumptions)
            witness = {k: model.eval(v, model_completion=True).as_long() for k, v in inputs.items()}
            return _verify(report, witness, left, right, assumptions, trace, expected)
        constraints = [symbolic(node, inputs) != 0 for node in assumptions]
        bounds = initial_bounds(inputs, assumptions) if interval else None
        if interval and bounds is None:
            report.old_paths = report.new_paths = 0
            report.empty_domain_proven = True
            report.status, report.reason = "UNSAT", "区间交集为空，输入域为空"
            return report
        partitions = groups(left, right, inputs, bounds, max_paths, shared_prefix or resync, resync, report)
        unknown_reason = ""
        for path, others in ((p, right_paths) for left_paths, right_paths in partitions for p in left_paths):
            # Hash-consed Z3 nodes: identical ASTs have the same live ID.
            opposites = set()
            if prune:
                negated = [c.arg(0) if z3.is_not(c) else z3.Not(c) for c in path.conditions]
                opposites = {c.get_id() for c in negated}
            for other in others:
                if report.pairs >= max_pairs:
                    raise Incomplete(f"路径组合超过上限 {max_pairs}")
                report.pairs += 1
                if prune and any(c.get_id() in opposites for c in other.conditions):
                    report.skipped += 1
                    continue
                query = (*constraints, *path.conditions, *other.conditions, path.returned != other.returned)
                try:
                    model = _solve(query, report, timeout_ms)
                except Undecided as exc:
                    unknown_reason = str(exc)
                    continue
                if model is not None:
                    witness = {k: model.eval(v, model_completion=True).as_long() for k, v in inputs.items()}
                    return _verify(report, witness, left, right, assumptions, trace)
        if not unknown_reason:
            return _no_witness(report, inputs, assumptions)
        report.status, report.reason = "UNKNOWN", unknown_reason
    except Undecided as exc:
        report.status, report.reason = "UNKNOWN", str(exc)
    except Unsupported as exc:
        report.status, report.reason = "UNSUPPORTED", str(exc)
    except (Incomplete, RecursionError) as exc:
        report.reason = str(exc)
    except ValueError as exc:
        # CPython limits decimal conversion even for valid hex literals and
        # Z3 models. Preserve the distinction between a host limit and a proof.
        if "integer string conversion" not in str(exc):
            raise
        report.status, report.reason = "INCOMPLETE", "整数转换超过当前 CPython 的十进制位数限制"
    return report
