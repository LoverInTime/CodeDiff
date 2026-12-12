import ast
from dataclasses import dataclass, replace

import z3

from .expression import symbolic
from .interval import TOP, Interval, abstract_value, refine
from .parser import Incomplete, Unsupported


@dataclass
class State:
    env: dict[str, z3.ArithRef]
    conditions: tuple = ()
    returned: z3.ArithRef | None = None
    intervals: dict[str, Interval] | None = None


@dataclass
class ExplorationStats:
    states: int = 0
    pruned_branches: int = 0
    statements: int = 0


def fork(state, stats):
    stats.states += 1
    bounds = None if state.intervals is None else state.intervals.copy()
    return replace(state, env=state.env.copy(), intervals=bounds)


def resume(statements, initial, limit, stats):
    leaves = 1

    def block(statements, states):
        nonlocal leaves
        for stmt in statements:
            following = []
            for state in states:
                if state.returned is not None:
                    following.append(state)
                    continue
                stats.statements += 1
                if isinstance(stmt, ast.Pass):
                    following.append(state)
                elif isinstance(stmt, ast.Assign):
                    value = symbolic(stmt.value, state.env)
                    name = stmt.targets[0].id
                    bounds = state.intervals
                    if bounds is not None:
                        bounds = {**bounds, name: abstract_value(stmt.value, bounds)}
                    following.append(replace(state, env={**state.env, name: value}, intervals=bounds))
                    stats.states += 1
                elif isinstance(stmt, ast.Return):
                    following.append(replace(state, returned=symbolic(stmt.value, state.env)))
                    stats.states += 1
                elif isinstance(stmt, ast.If):
                    guard = symbolic(stmt.test, state.env) != 0
                    branches = []
                    for truth, body, test in ((True, stmt.body, guard), (False, stmt.orelse, z3.Not(guard))):
                        bounds = None
                        if state.intervals is not None:
                            bounds = refine(stmt.test, truth, state.intervals)
                            if bounds is None:
                                stats.pruned_branches += 1
                                continue
                        branches.append((body, test, bounds))
                    leaves += len(branches) - 1
                    if leaves > limit:
                        raise Incomplete(f"单侧路径超过上限 {limit}")
                    for body, test, bounds in branches:
                        branch = replace(state, conditions=(*state.conditions, test), intervals=bounds)
                        stats.states += 1
                        following.extend(block(body, [branch]))
                else:
                    raise AssertionError(type(stmt))
            states = following
        return states

    return block(statements, [initial])


def completed(paths):
    if any(path.returned is None for path in paths):
        raise Unsupported("存在缺少 return 的语法路径")
    return paths


def explore(program, inputs, limit, *, interval=False, stats=None, bounds=None):
    if stats is None:
        stats = ExplorationStats()
    if interval and bounds is None:
        bounds = {name: TOP for name in inputs}
    initial = State(inputs.copy(), intervals=None if bounds is None else bounds.copy())
    stats.states += 1
    return completed(resume(program.body, initial, limit, stats))
