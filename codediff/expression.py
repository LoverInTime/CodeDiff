"""Symbolic values use Python's integer encoding of bool (0 or 1)."""
import ast
import operator

import z3

from .parser import Unsupported

ARITH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}
CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
       ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}


def symbolic(node, env, *, divisors=None):
    def visit(child):
        return symbolic(child, env, divisors=divisors)

    if isinstance(node, ast.Name):
        if node.id not in env:
            raise Unsupported(f"第 {node.lineno} 行变量 {node.id} 在部分路径上未赋值")
        return env[node.id]
    if isinstance(node, ast.Constant):
        return z3.IntVal(int(node.value))
    if isinstance(node, ast.BinOp):
        a, b = visit(node.left), visit(node.right)
        if isinstance(node.op, ast.Pow):
            return a * a
        if isinstance(node.op, ast.FloorDiv):
            return a / b  # Z3 Int division matches Python // for positive divisors.
        if isinstance(node.op, ast.Mod):
            if isinstance(node.right, ast.Name):
                if divisors is None:
                    raise Unsupported("变量取模需要合并模式检查除数")
                divisors.append(b)
                # Python remainder has the sign of b, unlike SMT-LIB mod.
                return z3.If(b > 0, a % b, -((-a) % (-b)))
            return a % b
        return ARITH[type(node.op)](a, b)
    if isinstance(node, ast.IfExp):
        return z3.If(visit(node.test) != 0, visit(node.body), visit(node.orelse))
    if isinstance(node, ast.UnaryOp):
        value = visit(node.operand)
        return -value if isinstance(node.op, ast.USub) else z3.If(value == 0, 1, 0)
    if isinstance(node, ast.Compare):
        values = list(map(visit, [node.left, *node.comparators]))
        tests = [CMP[type(op)](a, b) for op, a, b in zip(node.ops, values, values[1:])]
        return z3.If(z3.And(*tests), 1, 0)
    if isinstance(node, ast.BoolOp):
        result = visit(node.values[-1])
        for child in reversed(node.values[:-1]):
            value = visit(child)
            use_next = value != 0 if isinstance(node.op, ast.And) else value == 0
            result = z3.If(use_next, result, value)
        return result
    if isinstance(node, ast.Call):
        if node.func.id == "int":
            return visit(node.args[0])
        if node.func.id == "bool":
            return z3.If(visit(node.args[0]) != 0, 1, 0)
        a, b = map(visit, node.args)
        return z3.If(a <= b if node.func.id == "min" else a >= b, a, b)
    raise AssertionError(type(node))
