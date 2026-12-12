"""Check every necessary path pair until a concrete witness is verified."""
from dataclasses import dataclass, field
from time import perf_counter

import z3

from .concrete_executor import evaluate, run
from .expression import symbolic
from .interval import initial_bounds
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
    old_value: int | bool | None = None
    new_value: int | bool | None = None
    verified: bool = False
    exploration: ExplorationStats = field(default_factory=ExplorationStats)
    prefix_length: int = 0
    prefix_steps: int = 0
    common_returns: int = 0
    resynced: int = 0
    old_trace: list = field(default_factory=list)
    new_trace: list = field(default_factory=list)


def compare(old, new, function, assumes=(), *, max_paths=256, max_pairs=65536,
            timeout_ms=2000, prune=False, interval=False, shared_prefix=False, resync=False,
            trace=False):
    if any(type(v) is not int or v < 1 for v in (max_paths, max_pairs)):
        raise ValueError("路径与组合上限必须为正整数")
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= MAX_TIMEOUT_MS:
        raise ValueError(f"timeout_ms 必须是 1 至 {MAX_TIMEOUT_MS} 的整数")
    report = Report()
    try:
        left, right = parse(old, function), parse(new, function)
        if left.names != right.names:
            raise Unsupported("两侧的参数名称或顺序不一致")
        inputs = {name: z3.Int(name) for name in left.names}
        assumptions = [assumption(s, inputs) for s in assumes]
        constraints = [symbolic(node, inputs) != 0 for node in assumptions]
        bounds = initial_bounds(inputs, assumptions) if interval else None
        if interval and bounds is None:
            report.old_paths = report.new_paths = 0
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
                solver = z3.Solver()
                solver.set(timeout=timeout_ms)
                solver.add(*constraints, *path.conditions, *other.conditions, path.returned != other.returned)
                report.calls += 1
                start = perf_counter()
                verdict = solver.check()
                report.solve_ms += (perf_counter() - start) * 1000
                if verdict == z3.unknown:
                    unknown_reason = solver.reason_unknown() or "求解器返回 unknown"
                elif verdict == z3.sat:
                    model = solver.model()
                    witness = {k: model.eval(v, model_completion=True).as_long() for k, v in inputs.items()}
                    old_steps, new_steps = ([], []) if trace else (None, None)
                    a = run(left, witness, old_steps)
                    b = run(right, witness, new_steps)
                    if a == b or not all(evaluate(n, witness) for n in assumptions):
                        raise Incomplete("模型未通过具体解释器验证")
                    report.status, report.verified = "SAT", True
                    if trace:
                        report.old_trace, report.new_trace = old_steps, new_steps
                    report.inputs, report.old_value, report.new_value = witness, a, b
                    return report
        report.status = "UNKNOWN" if unknown_reason else "UNSAT"
        report.reason = unknown_reason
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
