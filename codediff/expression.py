"""Symbolic values use Python's integer encoding of bool (0 or 1)."""
import ast
import operator

import z3

from .parser import Unsupported

ARITH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}
CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
       ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}


def symbolic(node, env):
    def visit(child):
        return symbolic(child, env)

    if isinstance(node, ast.Name):
        if node.id not in env:
            raise Unsupported(f"第 {node.lineno} 行变量 {node.id} 在部分路径上未赋值")
        return env[node.id]
    if isinstance(node, ast.Constant):
        return z3.IntVal(int(node.value))
    if isinstance(node, ast.BinOp):
        return ARITH[type(node.op)](visit(node.left), visit(node.right))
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
        a, b = map(visit, node.args)
        return z3.If(a <= b if node.func.id == "min" else a >= b, a, b)
    raise AssertionError(type(node))
