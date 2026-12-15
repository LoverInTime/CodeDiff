"""Independent concrete replay of validated syntax with Python values."""
import ast
import operator

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
       ast.Pow: operator.pow, ast.Mod: operator.mod,
       ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
       ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}


def evaluate(node, env):
    def visit(child):
        return evaluate(child, env)

    if isinstance(node, ast.Name):
        return env[node.id]
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.BinOp):
        return OPS[type(node.op)](visit(node.left), visit(node.right))
    if isinstance(node, ast.IfExp):
        return visit(node.body if visit(node.test) else node.orelse)
    if isinstance(node, ast.UnaryOp):
        value = visit(node.operand)
        return -value if isinstance(node.op, ast.USub) else not value
    if isinstance(node, ast.Compare):
        left = visit(node.left)
        for op, child in zip(node.ops, node.comparators):
            right = visit(child)
            if not OPS[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BoolOp):
        for child in node.values:
            value = visit(child)
            if bool(value) != isinstance(node.op, ast.And):
                break
        return value
    if isinstance(node, ast.Call):
        if node.func.id == "int":
            return int(visit(node.args[0]))
        if node.func.id == "bool":
            return bool(visit(node.args[0]))
        a, b = map(visit, node.args)
        return min(a, b) if node.func.id == "min" else max(a, b)
    raise AssertionError(type(node))


def run(program, inputs, trace=None):
    """Optionally record the statement and value from the actual replay."""
    env = inputs.copy()

    def block(statements):
        for stmt in statements:
            if isinstance(stmt, ast.Return):
                value = evaluate(stmt.value, env)
                if trace is not None:
                    trace.append((stmt, value))
                return value
            if isinstance(stmt, ast.Assign):
                value = evaluate(stmt.value, env)
                env[stmt.targets[0].id] = value
                if trace is not None:
                    trace.append((stmt, value))
            elif isinstance(stmt, ast.If):
                taken = bool(evaluate(stmt.test, env))
                if trace is not None:
                    trace.append((stmt, taken))
                result = block(stmt.body if taken else stmt.orelse)
                if result is not None:
                    return result
            elif not isinstance(stmt, ast.Pass):
                raise AssertionError(type(stmt))
        return None

    return block(program.body)
