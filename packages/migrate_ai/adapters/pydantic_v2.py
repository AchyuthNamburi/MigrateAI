"""Conservative source analysis for the first Pydantic migration rule."""

import ast
import re
from collections import Counter
from dataclasses import dataclass

RULE_ID = "pydantic-v2.simple-model-dict.v2"
GUIDE = "https://docs.pydantic.dev/latest/migration/#changes-to-pydanticbasemodel"
MAX_SOURCE_BYTES = 256 * 1024
SIMPLE_TYPES = {"bool", "int", "str"}


@dataclass(frozen=True)
class Edit:
    line: int
    model: str
    offset: int


def _bindings(tree: ast.AST) -> Counter[str]:
    """Treat rebinding anywhere in the file as ambiguous."""
    names: Counter[str] = Counter()
    for node in ast.walk(tree):
        match node:
            case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
                names.update(alias.asname or alias.name.split(".")[0] for alias in aliases)
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                names[name] += 1
            case (
                ast.ClassDef(name=name)
                | ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
            ):
                names[name] += 1
            case (
                ast.arg(arg=name)
                | ast.MatchAs(name=name)
                | ast.MatchStar(name=name)
                | ast.MatchMapping(rest=name)
                | ast.ExceptHandler(name=name)
                | ast.TypeVar(name=name)
                | ast.ParamSpec(name=name)
                | ast.TypeVarTuple(name=name)
            ) if name is not None:
                names[name] += 1
    return names


def _simple_field(node: ast.stmt, bindings: Counter[str]) -> bool:
    if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
        return False
    if node.target.id.startswith(("_", "model_")) or node.target.id == "dict":
        return False
    annotation = node.annotation
    return (
        isinstance(annotation, ast.Name)
        and annotation.id in SIMPLE_TYPES
        and not bindings[annotation.id]
        and node.value is None
    )


def _model_names(tree: ast.Module) -> set[str]:
    bindings = _bindings(tree)
    if bindings["*"]:
        return set()
    base_names = {
        alias.asname or alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module == "pydantic" and node.level == 0
        for alias in node.names
        if alias.name == "BaseModel" and bindings[alias.asname or alias.name] == 1
    }
    models = {
        node.name
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and bindings[node.name] == 1
        and not (node.decorator_list or node.keywords or node.type_params)
        and len(node.bases) == 1
        and isinstance(node.bases[0], ast.Name)
        and node.bases[0].id in base_names
        and all(_simple_field(field, bindings) for field in node.body)
    }
    assigned_attributes = {
        node.value.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and isinstance(node.ctx, ast.Store | ast.Del)
    }
    return models - assigned_attributes


def propose(source: bytes) -> tuple[bytes, list[Edit]]:
    """Replace recognized `BaseModel.dict()` calls and preserve surrounding bytes."""
    if len(source) > MAX_SOURCE_BYTES:
        raise ValueError(f"Python source exceeds {MAX_SOURCE_BYTES} bytes")
    tree = ast.parse(source.decode("utf-8"))
    model_names = _model_names(tree)
    line_offsets = [0, *(match.end() for match in re.finditer(b"\n", source))]
    edits = []
    returned_models = _returned_model_parameters(tree, model_names)
    for node in ast.walk(tree):
        match node:
            case ast.Call(
                func=ast.Attribute(
                    value=receiver,
                    attr="dict",
                    end_lineno=line,
                    end_col_offset=column,
                ),
                args=[],
                keywords=[],
            ) if line is not None and column is not None:
                model = returned_models.get(node)
                if isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Name):
                    model = receiver.func.id
                offset = line_offsets[line - 1] + column - len(b"dict")
                if model in model_names and source[offset : offset + len(b"dict")] == b"dict":
                    edits.append(Edit(line, model, offset))

    updated = bytearray(source)
    edits.sort(key=lambda edit: edit.offset)
    for edit in reversed(edits):
        updated[edit.offset : edit.offset + len(b"dict")] = b"model_dump"
    return bytes(updated), edits


def _returned_model_parameters(tree: ast.Module, models: set[str]) -> dict[ast.Call, str]:
    """Recognize direct returns of unreassigned, locally annotated parameters."""
    returns = {}
    for function in tree.body:
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        bindings = _bindings(function)
        parameters = {
            arg.arg: arg.annotation.id
            for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
            if isinstance(arg.annotation, ast.Name)
            and arg.annotation.id in models
            and bindings[arg.arg] == 1
        }
        for stmt in function.body:
            match stmt:
                case ast.Return(
                    value=ast.Call(func=ast.Attribute(value=ast.Name(id=name))) as call
                ) if name in parameters:
                    returns[call] = parameters[name]
    return returns
