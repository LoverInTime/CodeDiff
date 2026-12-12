"""Partition the relational search by deterministic common-prefix history."""
import ast

import z3

from .parser import INTRINSICS
from .symbolic_executor import State, completed, explore, fork, resume


def matching_length(first, second):
    count = 0
    for a, b in zip(first, second):
        if ast.dump(a) != ast.dump(b):
            break
        count += 1
    return count


def straight_suffix(left, right):
    """One straight-line divergence, then a common straight-line suffix ending in return."""
    size = matching_length(reversed(left), reversed(right))
    if not size or not isinstance(left[-1], ast.Return):
        return None
    linear = (ast.Assign, ast.Pass)
    if not all(isinstance(s, linear) for s in [*left[:-1], *right[:-1]]):
        return None
    suffix = left[-size:]
    defined, needed = set(), set()
    for stmt in suffix:
        reads = {node.id for node in ast.walk(stmt)
                 if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
        needed.update(reads - defined - INTRINSICS)
        if isinstance(stmt, ast.Assign):
            defined.add(stmt.targets[0].id)
    return size, needed


def groups(left, right, inputs, bounds, limit, shared, resync, report):
    stats = report.exploration
    n = matching_length(left.body, right.body) if shared else 0
    report.prefix_length = n
    if not n:
        a = explore(left, inputs, limit, bounds=bounds, stats=stats)
        report.old_paths = len(a)
        b = explore(right, inputs, limit, bounds=bounds, stats=stats)
        report.new_paths = len(b)
        return [(a, b)]

    stats.states += 1
    prefix = resume(left.body[:n], State(inputs.copy(), intervals=bounds), limit, stats)
    report.prefix_steps = stats.statements
    old, new = left.body[n:], right.body[n:]
    suffix_plan = straight_suffix(old, new) if resync else None
    partitions = []
    # Reserve one leaf per prefix state, including common returns and future groups.
    old_count = new_count = len(prefix)
    for state in prefix:
        if state.returned is not None:
            report.common_returns += 1
            continue
        a, b = fork(state, stats), fork(state, stats)
        old_body, new_body = old, new
        if suffix_plan:
            size, needed = suffix_plan
            # These segments have no branches or returns: both PCs retain exactly
            # the common path condition. Check every read before first assignment.
            a, = resume(old[:-size], a, 1, stats)
            b, = resume(new[:-size], b, 1, stats)
            old_body, new_body = old[-size:], new[-size:]
            if all(k in a.env and k in b.env and z3.eq(a.env[k], b.env[k]) for k in needed):
                completed(resume(old_body, a, 1, stats))
                report.resynced += 1
                continue
        paths = completed(resume(old_body, a, limit - old_count + 1, stats))
        old_count += len(paths) - 1
        others = completed(resume(new_body, b, limit - new_count + 1, stats))
        new_count += len(others) - 1
        partitions.append((paths, others))
    report.old_paths, report.new_paths = old_count, new_count
    return partitions
