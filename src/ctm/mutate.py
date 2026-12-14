"""Plant small bugs (mutants) in chosen lines of a Python source file.

Each mutant replaces the text of one AST node that sits on a single line, so
every other line, comment and line number stays as it was.
"""

import ast
from dataclasses import dataclass

COMPARE_SWAP: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.GtE,
    ast.GtE: ast.Lt,
    ast.Gt: ast.LtE,
    ast.LtE: ast.Gt,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}
BINOP_SWAP: dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.FloorDiv,
    ast.FloorDiv: ast.Mult,
}
# Replacements that could bind differently to their neighbours get parentheses.
_NEEDS_PARENS = (ast.Compare, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.IfExp, ast.Lambda)


@dataclass(frozen=True)
class Mutant:
    operator: str
    line: int
    source: str


def mutate_node(node: ast.AST) -> list[tuple[str, ast.expr]]:
    """Every (operator, replacement) for one node."""
    out: list[tuple[str, ast.expr]] = []
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE_SWAP:
        op = COMPARE_SWAP[type(node.ops[0])]()
        out.append(("compare", ast.Compare(node.left, [op], node.comparators)))
    if isinstance(node, ast.BoolOp):
        op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        out.append(("boolop", ast.BoolOp(op, node.values)))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        out.append(("drop-not", node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in BINOP_SWAP:
        out.append(("binop", ast.BinOp(node.left, BINOP_SWAP[type(node.op)](), node.right)))
    if isinstance(node, ast.Constant):
        value: object = node.value
        if isinstance(value, bool):
            out.append(("bool-const", ast.Constant(not value)))
        elif type(value) is int:
            out.append(("int-const", ast.Constant(value + 1)))
    return out


def _char_offset(line: str, byte_col: int) -> int:
    """AST columns count UTF-8 bytes; string slicing counts characters."""
    return len(line.encode("utf-8")[:byte_col].decode("utf-8", "replace"))


def file_mutants(source: str, lines: set[int]) -> list[Mutant]:
    """Mutants for single-line nodes that sit on one of `lines`.

    Every mutant parses, differs from `source`, and is unique.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    src_lines = source.splitlines(keepends=True)
    starts = [0]
    for text in src_lines:
        starts.append(starts[-1] + len(text))
    seen: set[str] = set()
    out: list[Mutant] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.expr) or node.end_lineno != node.lineno:
            continue
        if node.lineno not in lines or node.end_col_offset is None:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            continue  # docstrings and other strings
        row = src_lines[node.lineno - 1]
        begin = starts[node.lineno - 1] + _char_offset(row, node.col_offset)
        end = starts[node.lineno - 1] + _char_offset(row, node.end_col_offset)
        for operator, new in mutate_node(node):
            text = ast.unparse(new)
            if isinstance(new, _NEEDS_PARENS):
                text = f"({text})"
            mutated = source[:begin] + text + source[end:]
            if mutated == source or mutated in seen:
                continue
            try:
                ast.parse(mutated)
            except SyntaxError:
                continue
            seen.add(mutated)
            out.append(Mutant(operator, node.lineno, mutated))
    return out
