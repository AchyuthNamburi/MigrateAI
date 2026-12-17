"""Static preview for a narrow Django 4.2 to 5.2 dependency and source upgrade."""

import ast
import re
from collections.abc import Mapping

from migrate_ai.adapters.pydantic_v2 import MAX_SOURCE_BYTES
from migrate_ai.repository.archive import Member
from migrate_ai.repository.draft import MAX_REVIEW_FILES, Draft

TARGET = "5.2.20"
DJANGO_LINE = re.compile(r"(?im)^[ \t]*django(?![\w.-])")
V42 = re.compile(
    r"(?:==\s*4\.2(?:\.\d+|\.\*)?|~=\s*4\.2(?:\.\d+)?|>=\s*4\.2(?:\.\d+)?\s*,\s*<\s*5(?:\.0){0,2})"
)
LOCKS = {"uv.lock", "poetry.lock", "pdm.lock", "pipfile.lock", "pylock.toml", "requirements.lock"}
OTHER_DECLARATIONS = {"pyproject.toml", "pipfile", "setup.py", "setup.cfg"}
EXCLUDED = {".github", ".venv", "node_modules", "tests", "vendor", "migrations", "security", "auth"}
GUIDE = "https://docs.djangoproject.com/en/5.2/howto/upgrade-version/"


def detects_django(members: Mapping[str, Member]) -> bool:
    requirements = members.get("requirements.txt")
    return bool(
        requirements and DJANGO_LINE.search(requirements.data.decode("utf-8", errors="replace"))
    )


def _update_requirements(original: bytes) -> tuple[bytes | None, list[str], str | None]:
    if len(original) > MAX_SOURCE_BYTES:
        return None, [], "The root requirements file exceeds the analysis limit."
    try:
        text = original.decode("utf-8")
    except UnicodeDecodeError:
        return None, [], "The root requirements file must use UTF-8."
    if any(
        line.lstrip().startswith("-") or line.rstrip().endswith("\\") for line in text.splitlines()
    ):
        return None, [], "Requirements includes, options, and continuations need manual review."
    declarations = list(
        re.finditer(r"(?im)^([ \t]*Django)(?![\w.-])([^#\r\n]*)(?=[#\r\n]|$)", text)
    )
    if len(declarations) != 1:
        return None, [], "Use one direct Django 4.2 declaration in the root requirements.txt."
    match = declarations[0]
    spec = match[2]
    if not V42.fullmatch(spec.strip()):
        return None, [], "The Django declaration does not select a supported 4.2 version range."
    padding = spec[len(spec.rstrip()) :]
    updated = text[: match.start()] + f"{match[1]}=={TARGET}{padding}" + text[match.end() :]
    return updated.encode(), [f"Django {spec.strip()}"], None


def patch_utc_imports(source: bytes) -> tuple[bytes, int]:
    """Rewrite unambiguous top-level imports of Django's removed UTC alias."""
    text = source.decode("utf-8")
    nodes = ast.parse(text).body
    offsets = [0, *(match.end() for match in re.finditer(rb"\n", source))]
    edits = []
    for node in nodes:
        if (
            not isinstance(node, ast.ImportFrom)
            or node.level
            or node.module != "django.utils.timezone"
        ):
            continue
        if (
            len(node.names) != 1
            or node.names[0].name != "utc"
            or node.lineno != node.end_lineno
            or node.col_offset
        ):
            continue
        start = offsets[node.lineno - 1]
        end = start + node.end_col_offset
        line_end = source.find(b"\n", end)
        remainder = source[end : line_end if line_end >= 0 else len(source)]
        if remainder.lstrip(b" \t\r") and not remainder.lstrip(b" \t").startswith(b"#"):
            continue
        name = node.names[0].asname or "utc"
        ending = b"\r\n" if remainder.endswith(b"\r") else b"\n"
        replacement = ending.join(
            (f"from datetime import timezone as {name}".encode(), f"{name} = {name}.utc".encode())
        )
        edits.append((start, end, replacement))
    result = source
    for start, end, replacement in reversed(edits):
        result = result[:start] + replacement + result[end:]
    if edits:
        ast.parse(result.decode("utf-8"))
    return result, len(edits)


def plan_django(members: Mapping[str, Member]) -> Draft:
    files = {path: member.data for path, member in members.items() if not member.directory}
    python_count = sum(path.endswith(".py") for path in files)
    dependency, detected, reason = _update_requirements(files.get("requirements.txt", b""))
    if any(path.rsplit("/", 1)[-1].lower() in LOCKS for path in files):
        reason = (
            "A dependency lockfile is present. Regenerate it after reviewing the Django upgrade."
        )
    elif any(
        path != "requirements.txt"
        and b"django" in data.lower()
        and (
            path.rsplit("/", 1)[-1].lower() in OTHER_DECLARATIONS
            or path.rsplit("/", 1)[-1].lower().startswith("requirements")
        )
        for path, data in files.items()
    ):
        reason = "Django appears in another dependency file. Review all declarations together."
    notices = [
        "Static preview. Verify your project on the Django 5.0 and 5.1 upgrade checkpoints, then test on Django 5.2. Use obsolete versions only in disposable test environments.",
        "Check timezone settings, database support, third-party apps, and system checks before deployment.",
    ]
    changes = {}
    count = 0
    if reason is None and dependency is not None:
        changes["requirements.txt"] = dependency
        for path, data in files.items():
            if (
                not path.endswith(".py")
                or EXCLUDED.intersection(path.lower().split("/"))
                or b"django.utils.timezone" not in data
                or len(data) > MAX_SOURCE_BYTES
            ):
                continue
            try:
                candidate, edits = patch_utc_imports(data)
            except (SyntaxError, ValueError, RecursionError):
                continue
            if edits:
                changes[path] = candidate
                count += edits
        if len(changes) > MAX_REVIEW_FILES:
            reason = "Too many files match this rule for one reviewed export."
    return Draft(
        {} if reason else changes, len(files), python_count, count, detected, notices, reason
    )
