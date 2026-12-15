"""Check the entire target function, including code after a return."""
import ast
from dataclasses import dataclass


class Unsupported(ValueError):
    pass


class Incomplete(RuntimeError):
    pass


@dataclass
class Program:
    names: tuple[str, ...]
    body: list[ast.stmt]


def reject(node, reason):
    raise Unsupported(f"第 {node.lineno} 行 {type(node).__name__}: {reason}")


BINARY = (ast.Add, ast.Sub, ast.Mult)
COMPARE = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)
INTRINSICS = {"min", "max", "int", "bool"}


def validate_expr(node, names, *, finite=False, variable_mod=False):
    if isinstance(node, ast.Constant) and type(node.value) in (int, bool):
        return
    if isinstance(node, ast.Name) and node.id in names:
        return
    if isinstance(node, ast.IfExp):
        children = [node.test, node.body, node.orelse]
    elif isinstance(node, ast.BinOp) and isinstance(node.op, BINARY):
        children = [node.left, node.right]
    elif (variable_mod and isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod)
          and isinstance(node.right, ast.Name)):
        children = [node.left, node.right]
    elif (isinstance(node, ast.BinOp) and isinstance(node.right, ast.Constant)
          and type(node.right.value) is int and node.right.value > 0
          and (isinstance(node.op, (ast.FloorDiv, ast.Mod))
               or (isinstance(node.op, ast.Pow) and node.right.value == 2)
               or (finite and isinstance(node.op, ast.Div)))):
        children = [node.left, node.right]
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.Not)):
        children = [node.operand]
    elif isinstance(node, ast.BoolOp):
        children = node.values
    elif isinstance(node, ast.Compare) and all(isinstance(op, COMPARE) for op in node.ops):
        children = [node.left, *node.comparators]
    elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
          and node.func.id in INTRINSICS and not node.keywords
          and len(node.args) == (1 if node.func.id in {"int", "bool"} else 2)):
        children = node.args
    else:
        reject(node, "不支持的表达式、运算符或变量")
    for child in children:
        validate_expr(child, names, finite=finite, variable_mod=variable_mod)


def parse(source, function, *, finite=False, variable_mod=False):
    try:
        module = ast.parse(source)
        compile(module, "<codediff>", "exec")  # Syntax checks only. Never run the code object.
    except (SyntaxError, ValueError) as exc:
        raise Unsupported(str(exc)) from exc
    matches = []
    for node in module.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        if not isinstance(node, ast.FunctionDef) or node.decorator_list or node.name in INTRINSICS:
            reject(node, "模块仅支持普通函数定义")
        if node.name == "__builtins__":
            reject(node, "模块不能重新绑定 __builtins__，否则内置函数查找语义改变")
        # Only bare builtin names, never arbitrary executable annotations.
        args = node.args
        annotations = [node.returns, *(p.annotation for p in ast.walk(args) if isinstance(p, ast.arg))]
        if (args.defaults or any(args.kw_defaults) or getattr(node, "type_params", [])
                or any(a is not None and not (isinstance(a, ast.Name) and a.id in {"int", "bool"})
                       for a in annotations)):
            reject(node, "不支持默认值、类型参数或非 int/bool 注解")
        if node.name == function:
            matches.append(node)
    if len(matches) != 1:
        raise Unsupported(f"需要唯一的目标函数 {function}")
    fn = matches[0]
    args = fn.args
    names = tuple(arg.arg for arg in args.args)
    if args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or len(names) != len(set(names)):
        reject(fn, "仅支持名称唯一的普通位置参数")
    locals_ = set(names) | {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    if locals_ & INTRINSICS:
        reject(fn, "参数和局部变量不能遮蔽 min/max/int/bool")
    if ast.get_docstring(fn, clean=False) is not None:
        fn.body = fn.body[1:]
    if finite:
        # Numeric x **= 2 in a historical patch. No general augmented assignment.
        fn = _SquareAssignment().visit(fn)
    for node in ast.walk(fn):
        if node is fn:
            continue
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            expr = node.value
        elif isinstance(node, ast.If):
            expr = node.test
        elif isinstance(node, ast.Return) and node.value is not None:
            expr = node.value
        elif isinstance(node, ast.stmt) and not isinstance(node, ast.Pass):
            reject(node, "不支持的语句或赋值目标")
        else:
            continue
        validate_expr(expr, locals_, finite=finite, variable_mod=variable_mod)
    return Program(names, fn.body)


class _SquareAssignment(ast.NodeTransformer):
    def visit_AugAssign(self, node):
        if not isinstance(node.op, ast.Pow) or not isinstance(node.target, ast.Name):
            return node
        read = ast.copy_location(ast.Name(id=node.target.id, ctx=ast.Load()), node.target)
        rhs = ast.copy_location(ast.BinOp(left=read, op=node.op, right=node.value), node)
        return ast.copy_location(ast.Assign(targets=[node.target], value=rhs), node)


def assumption(source, names):
    if not isinstance(source, str):
        raise Unsupported("前置条件和预期变化条件必须用字符串表示")
    try:
        node = ast.parse(source, mode="eval").body
    except (SyntaxError, ValueError) as exc:
        raise Unsupported(str(exc)) from exc
    validate_expr(node, names)
    return node
