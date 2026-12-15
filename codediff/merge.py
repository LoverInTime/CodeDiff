"""Compile a loop-free function into a shared Z3 expression DAG."""
import ast

import z3

from .expression import symbolic
from .parser import Unsupported


def merged_output(program, inputs, stats, hazards):
    """Return a total output expression. Each live environment is valid under its guard."""
    exits = []

    def value(node, env, live):
        # Conservatively require nonzero divisors throughout a reached expression,
        # even in short-circuit operands. Never use Z3's totalized mod-by-zero.
        divisors = []
        result = symbolic(node, env, divisors=divisors)
        hazards.extend(z3.And(live, b == 0) for b in divisors)
        return result

    def block(body, env, live):
        stats.states += 1
        for stmt in body:
            stats.statements += 1
            if isinstance(stmt, ast.Return):
                exits.append((live, value(stmt.value, env, live)))
                return None
            if isinstance(stmt, ast.Assign):
                env[stmt.targets[0].id] = value(stmt.value, env, live)
            elif isinstance(stmt, ast.If):
                guard = value(stmt.test, env, live) != 0
                before = len(exits)
                a = block(stmt.body, env.copy(), z3.And(live, guard))
                b = block(stmt.orelse, env.copy(), z3.And(live, z3.Not(guard)))
                if a is None and b is None:
                    return None
                if a is None or b is None:
                    env, live = a or b
                    continue
                # A variable local to only one surviving branch is not definitely bound.
                yes, no = a[0], b[0]
                env = {k: yes[k] if z3.eq(yes[k], no[k]) else z3.If(guard, yes[k], no[k])
                       for k in yes if k in no}
                if len(exits) != before:
                    live = z3.Or(a[1], b[1])
            elif not isinstance(stmt, ast.Pass):
                raise AssertionError(type(stmt))
        return env, live

    if block(program.body, inputs.copy(), z3.BoolVal(True)) is not None:
        raise Unsupported("存在缺少 return 的语法路径")
    # Exit guards partition the inputs. The last exit is the only remaining case.
    result = exits[-1][1]
    for guard, output in reversed(exits[:-1]):
        result = z3.If(guard, output, result)
    return result


def dag_size(expr):
    seen, todo = set(), [expr]
    while todo:
        node = todo.pop()
        if node.get_id() not in seen:
            seen.add(node.get_id())
            todo.extend(node.children())
    return len(seen)
