"""Reviewed React 18 → 19 package and entry-point transformations."""

import json
import re
from collections.abc import Mapping

import tree_sitter_javascript
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from migrate_ai.adapters.capabilities import REACT_TARGET
from migrate_ai.adapters.pydantic_v2 import MAX_SOURCE_BYTES
from migrate_ai.repository.archive import Member
from migrate_ai.repository.draft import MAX_REVIEW_FILES, Draft

V18 = re.compile(r"[~^]?18(?:\.\d+){0,2}")
LOCKS = {
    "package-lock.json",
    "npm-shrinkwrap.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "bun.lock",
    "bun.lockb",
}
LANGUAGES = {
    "js": Language(tree_sitter_javascript.language()),
    "jsx": Language(tree_sitter_javascript.language()),
    "mjs": Language(tree_sitter_javascript.language()),
    "ts": Language(tree_sitter_typescript.language_typescript()),
    "tsx": Language(tree_sitter_typescript.language_tsx()),
}


def _object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate package.json keys")
    return result


def _manifest(member: Member | None) -> dict | None:
    if member is None or member.directory or len(member.data) > MAX_SOURCE_BYTES:
        return None
    try:
        data = json.loads(member.data.decode("utf-8"), object_pairs_hook=_object)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def detects_react(members: Mapping[str, Member]) -> bool:
    manifest = _manifest(members.get("package.json")) or {}
    dependencies = manifest.get("dependencies")
    return isinstance(dependencies, dict) and bool(
        V18.fullmatch(str(dependencies.get("react", "")))
    )


def _patch_manifest(source: bytes, replacements: dict[str, str]) -> bytes | None:
    updated = source.decode("utf-8")
    for name, version in replacements.items():
        key = re.escape(json.dumps(name))
        updated, count = re.subn(
            rf'({key}\s*:\s*)"[^"\\]*"', lambda m, value=version: m[1] + json.dumps(value), updated
        )
        if count != 1:
            return None
    return updated.encode("utf-8")


def _walk(node: Node):
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.named_children))


def _patch_entry(source: bytes, language: Language) -> bytes:
    try:
        source.decode("utf-8")
    except UnicodeDecodeError:
        return source
    parser = Parser(language)
    root = parser.parse(source).root_node
    if root.has_error:
        return source
    nodes = list(_walk(root))
    identifiers = [node.text for node in nodes if node.type == "identifier"]
    if b"createRoot" in identifiers:
        return source
    for statement in root.named_children:
        if statement.type != "import_statement":
            continue
        package = statement.child_by_field_name("source")
        if package is None or package.text not in {b'"react-dom"', b"'react-dom'"}:
            continue
        clause = statement.named_children[0]
        if clause.type != "import_clause" or len(clause.named_children) != 1:
            continue
        binding = clause.named_children[0]
        if binding.type != "identifier" or identifiers.count(binding.text) != 2:
            continue
        for top in root.named_children:
            call = (
                top.named_children[0]
                if top.type == "expression_statement" and top.named_children
                else None
            )
            if call is None or call.type != "call_expression":
                continue
            function = call.child_by_field_name("function")
            arguments = call.child_by_field_name("arguments")
            if function is None or function.text != binding.text + b".render" or arguments is None:
                continue
            args = arguments.named_children
            if len(args) != 2 or any(arg.type in {"comment", "spread_element"} for arg in args):
                continue
            element, container = args
            # Preserve argument order and evaluate each argument exactly once.
            replacement = (
                b";((view, container) => createRoot(container).render(view))("
                + element.text
                + b", "
                + container.text
                + b")"
            )
            edits = [
                (call.start_byte, call.end_byte, replacement),
                (
                    statement.start_byte,
                    statement.end_byte,
                    b'import { createRoot } from "react-dom/client";',
                ),
            ]
            result = source
            for start, end, text in sorted(edits, reverse=True):
                result = result[:start] + text + result[end:]
            return source if parser.parse(result).root_node.has_error else result
    return source


def plan_react(members: Mapping[str, Member]) -> Draft:
    files = {path: member for path, member in members.items() if not member.directory}
    python_count = sum(path.endswith(".py") for path in files)
    detected = []
    notices = [
        "Static syntax and archive checks only. Reinstall dependencies and run the project's tests before using the migration."
    ]
    reason = None
    changes = {}
    edits = 0
    manifest = _manifest(files.get("package.json"))
    if not manifest or not detects_react(files):
        reason = "This path requires a root package.json with a direct React 18 dependency."
    elif any(path.rsplit("/", 1)[-1] in LOCKS for path in files):
        reason = "A JavaScript lockfile is present. This preview does not regenerate lockfiles."
    elif manifest.get("workspaces") or any(path.endswith("/package.json") for path in files):
        reason = "Multi-package repositories need a coordinated React upgrade."
    else:
        deps = manifest["dependencies"]
        dev = manifest.get("devDependencies", {})
        if not isinstance(dev, dict) or not V18.fullmatch(str(deps.get("react-dom", ""))):
            reason = "Declare React and React DOM in compatible version 18 ranges in dependencies."
        elif {
            "next",
            "react-native",
            "react-server-dom-webpack",
            "react-server-dom-turbopack",
            "react-server-dom-parcel",
        }.intersection(deps | dev):
            reason = (
                "This repository requires a framework-specific or server-rendering migration path."
            )
        elif (
            manifest.get("overrides")
            or manifest.get("resolutions")
            or manifest.get("peerDependencies")
        ):
            reason = (
                "Package overrides, resolutions, or peer dependencies need manual coordination."
            )
        else:
            replacements = {"react": REACT_TARGET, "react-dom": REACT_TARGET}
            for name in ("@types/react", "@types/react-dom"):
                installed = (deps | dev).get(name)
                if installed is not None:
                    if not isinstance(installed, str) or not V18.fullmatch(installed):
                        reason = (
                            "React TypeScript declarations use a range that needs manual review."
                        )
                    replacements[name] = "^19.0.0"
            updated = _patch_manifest(files["package.json"].data, replacements)
            if reason is None and updated is not None:
                detected = [f"react {deps['react']}", f"react-dom {deps['react-dom']}"]
                changes["package.json"] = updated
            elif reason is None:
                reason = "React dependency entries are ambiguous in package.json."
    if reason is None:
        manual = 0
        for path, member in files.items():
            language = LANGUAGES.get(path.rsplit(".", 1)[-1])
            if (
                language is None
                or len(member.data) > MAX_SOURCE_BYTES
                or b"react-dom" not in member.data
                or set(path.lower().split("/")).intersection(
                    {".github", "dist", "node_modules", "tests", "vendor"}
                )
            ):
                continue
            candidate = _patch_entry(member.data, language)
            if candidate != member.data:
                changes[path] = candidate
                edits += 1
            elif b".render" in member.data or b"hydrate" in member.data:
                manual += 1
        if manual:
            notices.append(
                f"Review {manual} source files with render or hydration calls that were left unchanged."
            )
        if not edits:
            notices.append(
                "No recognized legacy render calls matched. The draft updates dependency declarations only."
            )
        if len(changes) > MAX_REVIEW_FILES:
            reason = "Too many source files match for one reviewed export."
    return Draft(
        {} if reason else changes, len(files), python_count, edits, detected, notices, reason
    )
