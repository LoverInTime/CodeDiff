"""Closed integer intervals. Only the two infinity sentinels are floats."""
import ast
from dataclasses import dataclass
from math import inf


@dataclass(frozen=True)
class Interval:
    lower: int | float = -inf
    upper: int | float = inf

    @property
    def empty(self):
        return self.lower > self.upper

    def intersect(self, other):
        lower = max(self.lower, other.lower)
        upper = min(self.upper, other.upper)
        return BOTTOM if lower > upper else Interval(lower, upper)

    def negate(self):
        return BOTTOM if self.empty else Interval(-self.upper, -self.lower)

    def add(self, other):
        if self.empty or other.empty:
            return BOTTOM
        # Keep finite arithmetic in Python integers, even beyond float range.
        lower = -inf if -inf in (self.lower, other.lower) else self.lower + other.lower
        upper = inf if inf in (self.upper, other.upper) else self.upper + other.upper
        return Interval(lower, upper)

    def subtract(self, other):
        return self.add(other.negate())

    def multiply(self, other):
        if self.empty or other.empty:
            return BOTTOM
        corners = [endpoint_product(a, b) for a in (self.lower, self.upper)
                   for b in (other.lower, other.upper)]
        return Interval(min(corners), max(corners))

    def minimum(self, other):
        if self.empty or other.empty:
            return BOTTOM
        return Interval(min(self.lower, other.lower), min(self.upper, other.upper))

    def maximum(self, other):
        if self.empty or other.empty:
            return BOTTOM
        return Interval(max(self.lower, other.lower), max(self.upper, other.upper))


TOP = Interval()
BOTTOM = Interval(1, 0)


def endpoint_product(a, b):
    # Extrema are the limits of the four finite corner products as bounds
    # approach infinity. A fixed zero times a growing finite bound stays zero.
    if a == 0 or b == 0:
        return 0
    if abs(a) == inf or abs(b) == inf:
        return -inf if (a < 0) != (b < 0) else inf
    return a * b


def abstract_value(node, env):
    if isinstance(node, ast.Constant) and type(node.value) in (int, bool):
        return Interval(int(node.value), int(node.value))
    if isinstance(node, ast.Name):
        return env.get(node.id, TOP)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return abstract_value(node.operand, env).negate()
    if isinstance(node, ast.BinOp):
        operation = {ast.Add: Interval.add, ast.Sub: Interval.subtract,
                     ast.Mult: Interval.multiply}.get(type(node.op))
        if operation:
            return operation(abstract_value(node.left, env), abstract_value(node.right, env))
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ("min", "max") and len(node.args) == 2 and not node.keywords):
        a, b = (abstract_value(arg, env) for arg in node.args)
        return a.minimum(b) if node.func.id == "min" else a.maximum(b)
    return TOP


REVERSE = {ast.Lt: ast.Gt, ast.LtE: ast.GtE, ast.Gt: ast.Lt, ast.GtE: ast.LtE,
           ast.Eq: ast.Eq, ast.NotEq: ast.NotEq}
COMPLEMENT = {ast.Lt: ast.GtE, ast.LtE: ast.Gt, ast.Gt: ast.LtE, ast.GtE: ast.Lt,
              ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}


def narrow(current, op, c):
    if op is ast.NotEq:
        if current.lower == c:
            return current.intersect(Interval(c + 1, inf))
        if current.upper == c:
            return current.intersect(Interval(-inf, c - 1))
        return current  # An interior hole cannot be represented.
    bounds = {ast.Lt: Interval(-inf, c - 1), ast.LtE: Interval(-inf, c),
              ast.Gt: Interval(c + 1, inf), ast.GtE: Interval(c, inf),
              ast.Eq: Interval(c, c)}
    return current.intersect(bounds[op])


def refine(test, truth, env):
    """Return a separate branch environment, or None for proven emptiness."""
    branch = env.copy()
    if not isinstance(test, ast.Compare) or len(test.ops) != 1:
        return branch
    op = type(test.ops[0])
    if op not in REVERSE:
        return branch
    var, literal = test.left, test.comparators[0]
    if not isinstance(var, ast.Name):
        var, literal = literal, var
        op = REVERSE[op]
    negative = isinstance(literal, ast.UnaryOp) and isinstance(literal.op, ast.USub)
    if negative:
        literal = literal.operand
    if not (isinstance(var, ast.Name) and isinstance(literal, ast.Constant)
            and type(literal.value) is int):
        return branch
    c = -literal.value if negative else literal.value
    interval = narrow(env.get(var.id, TOP), op if truth else COMPLEMENT[op], c)
    if interval.empty:
        return None
    branch[var.id] = interval
    return branch


def initial_bounds(names, assumptions):
    """Extract necessary comparisons only from conjunctions and comparison chains."""
    def comparisons(node):
        if isinstance(node, ast.Constant) and not node.value:
            yield node
        elif isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
            for part in node.values:
                yield from comparisons(part)
        elif isinstance(node, ast.Compare):
            left = node.left
            for op, right in zip(node.ops, node.comparators):
                yield ast.Compare(left=left, ops=[op], comparators=[right])
                left = right

    env = {name: TOP for name in names}
    atoms = []
    for condition in assumptions:
        for atom in comparisons(condition):
            if isinstance(atom, ast.Constant):
                return None  # A required conjunct is literally False or 0.
            atoms.append(atom)
    # Intersect positive bounds before removing endpoints or singleton values.
    for atom in sorted(atoms, key=lambda a: isinstance(a.ops[0], ast.NotEq)):
        env = refine(atom, True, env)
        if env is None:
            break
    return env
