"""Exact, bounded impact counts via disjoint integer boxes or reference enumeration."""
from collections.abc import Mapping, Set
from dataclasses import dataclass, field
from itertools import groupby, islice, product
from math import prod
from time import perf_counter

import z3

from .concrete_executor import evaluate, run
from .parser import Incomplete, Unsupported

Box = tuple[tuple[int, int], ...]
OUTSIDE, SAME, CHANGED = range(3)


class Undecided(Exception):
    """At least one box has no proof of uniformity."""


@dataclass
class Impact:
    names: tuple[str, ...]
    total: int
    eligible: int = 0
    changed: int = 0
    regions: list[Box] = field(default_factory=list)
    examined: int = 0

    def record(self, box, label):
        volume = prod(hi - lo + 1 for lo, hi in box)
        if label != OUTSIDE:
            self.eligible += volume
        if label == CHANGED:
            self.changed += volume
            self.regions.append(box)


def coalesce(boxes, dimensions):
    """Join adjacent changed boxes only when all other projections coincide."""
    for axis in reversed(range(dimensions)):
        def key(box):
            return box[:axis] + box[axis+1:]
        combined = []
        for _, group in groupby(sorted(boxes, key=lambda b: (key(b), b[axis])), key):
            current = next(group)
            for box in group:
                if current[axis][1] + 1 == box[axis][0]:
                    span = (current[axis][0], box[axis][1])
                    current = current[:axis] + (span,) + current[axis+1:]
                else:
                    combined.append(current)
                    current = box
            combined.append(current)
        boxes = combined
    return sorted(boxes)


def checked_box(names, ranges):
    if not names or not isinstance(ranges, Mapping) or set(ranges) != set(names):
        raise Unsupported("请为每个参数各指定一个范围，不能遗漏或多写")

    def endpoints(span):
        if isinstance(span, (Mapping, Set, bytes, bytearray, memoryview)):
            raise Unsupported("每个范围应按顺序提供两个整数，请使用 (下界, 上界)")
        # Three items are sufficient to reject an overlong or unbounded input.
        return tuple(islice(span, 3))

    try:
        box = tuple(endpoints(ranges[k]) for k in names)
    except TypeError as exc:
        raise Unsupported("参数范围必须是两个整数") from exc
    if any(len(b) != 2 or any(type(v) is not int for v in b) or b[0] > b[1] for b in box):
        raise Unsupported("每个范围都需要两个整数，且下界不能大于上界")
    return box


def measure(left, right, assumptions, variables, box, formulas, report,
            *, timeout_ms, max_checks, max_points):
    names = left.names
    result = Impact(names, prod(hi-lo+1 for lo, hi in box))

    def actual(point):
        values = dict(zip(names, point))
        if not all(evaluate(a, values) for a in assumptions):
            return OUTSIDE
        try:
            a, b = run(left, values), run(right, values)
        except KeyError as exc:
            raise Unsupported(f"变量 {exc} 未赋值") from exc
        except (ArithmeticError, ValueError) as exc:
            raise Incomplete(f"具体运算失败，停止统计：{exc}") from exc
        if a is None or b is None:
            raise Unsupported("输入可到达缺少 return 的函数结尾")
        return SAME if a == b else CHANGED

    if formulas is None:
        if result.total > max_points:
            raise Incomplete(f"枚举输入数量超过上限 {max_points}")
        for point in product(*(range(lo, hi+1) for lo, hi in box)):
            result.examined += 1
            result.record(tuple((v, v) for v in point), actual(point))
    else:
        allowed, different = formulas
        categories = (z3.Not(allowed), z3.And(allowed, z3.Not(different)),
                      z3.And(allowed, different))
        xs = [variables[k] for k in names]
        solver = z3.Solver()
        solver.set(timeout=timeout_ms)
        pending = [box]
        while pending:
            if report.calls >= max_checks:
                raise Incomplete(f"影响范围查询超过上限 {max_checks}，未给出部分计数")
            current = pending.pop()
            corner = tuple(lo for lo, hi in current)
            label = actual(corner)
            result.examined += 1
            solver.push()
            for x, (lo, hi) in zip(xs, current):
                solver.add(x >= lo, x <= hi)
            solver.add(z3.Not(categories[label]))
            start = perf_counter()
            verdict = solver.check()
            report.solve_ms += (perf_counter() - start) * 1000
            report.calls += 1
            if verdict == z3.unknown:
                raise Undecided(solver.reason_unknown() or "范围查询未决")
            if verdict == z3.unsat:
                result.record(current, label)
            else:
                model = solver.model()
                other = tuple(model.eval(x, model_completion=True).as_long() for x in xs)
                if (not all(lo <= v <= hi for v, (lo, hi) in zip(other, current))
                        or actual(other) == label):
                    raise Incomplete("范围分割的模型未通过具体回放")
                # Split a coordinate separating the two witnessed classes.
                axes = [i for i in range(len(xs)) if corner[i] != other[i]]
                # Don't subdivide an irrelevant wide axis just because the model
                # happened to assign a different value to it.
                axis = next((i for i in axes if actual(corner[:i] + (other[i],) + corner[i+1:]) != label),
                            max(axes, key=lambda i: current[i][1] - current[i][0]))
                lo, hi = current[axis]
                mid = (lo + hi) // 2
                for span in ((mid+1, hi), (lo, mid)):
                    pending.append(current[:axis] + (span,) + current[axis+1:])
            solver.pop()
    result.regions = coalesce(result.regions, len(names))
    return result
