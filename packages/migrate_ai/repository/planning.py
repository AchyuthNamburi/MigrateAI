"""Build a static, reviewable Pydantic migration draft from a repository snapshot."""

import ast
import re
from collections.abc import Mapping

from packaging.version import Version

from migrate_ai.adapters.capabilities import DJANGO, PYDANTIC, REACT, REGISTRY
from migrate_ai.adapters.django_v52 import detects_django, plan_django
from migrate_ai.adapters.pydantic_v2 import MAX_SOURCE_BYTES, propose
from migrate_ai.adapters.react_v19 import detects_react, plan_react
from migrate_ai.domain import sha256
from migrate_ai.repository.archive import Member, read_archive, write_archive
from migrate_ai.repository.draft import MAX_REVIEW_FILES, Draft
from migrate_ai.repository.github import RepositoryError, Snapshot
from migrate_ai.verification import SOURCE_PATH

TARGET = "2.12.5"
FASTAPI_TARGET = "0.128.0"
WHOLE_PIN = re.compile(r"==\s*(\d+(?:\.\d+){1,2})")
PYDANTIC_V1 = re.compile(
    r"==\s*1(?:\.\d+){0,2}(?:\.\*)?|~=\s*1\.\d+(?:\.\d+)?|>=\s*1(?:\.\d+){0,2}\s*,\s*<\s*2(?:\.0){0,2}"
)
REQUIREMENT = re.compile(r"(?i)^(?P<name>pydantic|fastapi)(?![\w.\-])(?P<specifier>.*)$")
OMIT_SCAN = {
    ".git",
    ".github",
    ".venv",
    "node_modules",
    "tests",
    "test",
    "vendor",
    "migrations",
    "auth",
    "security",
    "infrastructure",
}
LOCKS = {"uv.lock", "poetry.lock", "pdm.lock", "pipfile.lock", "pylock.toml", "requirements.lock"}


def example_snapshot(path: str = PYDANTIC) -> Snapshot:
    if path == DJANGO:
        members = {
            "app.py": Member(SOURCE_PATH.with_name("django_v42.py").read_bytes()),
            "requirements.txt": Member(b"Django==4.2.30\n"),
            "README.md": Member(
                b"# Django event example\n\nA simple view that saves a UTC timestamp.\n"
            ),
        }
        archive = write_archive("example", members, {})
        return Snapshot("example/django-events", "bundled example", sha256(archive), archive)
    if path == REACT:
        members = {
            "package.json": Member(
                b'{"name":"counter-example","dependencies":{"react":"^18.3.1","react-dom":"^18.3.1"}}\n'
            ),
            "src/main.jsx": Member(
                b'import React from "react";\nimport ReactDOM from "react-dom";\n\nReactDOM.render(<h1>Counter</h1>, document.getElementById("root"));\n'
            ),
            "index.html": Member(b'<!doctype html>\n<div id="root"></div>\n'),
        }
        archive = write_archive("example", members, {})
        return Snapshot("example/react-counter", "bundled example", sha256(archive), archive)
    members = {
        "app.py": Member(SOURCE_PATH.read_bytes()),
        "requirements.txt": Member(b"fastapi==0.115.14\npydantic==1.10.26\n"),
        "README.md": Member(
            b"# Item API\n\nA small FastAPI application with a validated item endpoint.\n"
        ),
        ".gitignore": Member(b".venv/\n__pycache__/\n"),
    }
    archive = write_archive("example", members, {})
    return Snapshot("example/item-api", "bundled example", sha256(archive), archive)


def _manifest(data: bytes) -> tuple[bytes | None, list[str], str | None]:
    if len(data) > MAX_SOURCE_BYTES:
        return None, [], "The root requirements file exceeds the analysis limit."
    try:
        lines = data.decode("utf-8").splitlines(keepends=True)
    except UnicodeDecodeError:
        return None, [], "The root requirements file must use UTF-8."
    detected = []
    updated = []
    found = set()
    problems = []
    for line in lines:
        content = line.rstrip("\r\n")
        raw, comment, text = content.partition("#")
        match = REQUIREMENT.fullmatch(raw.strip())
        replacement = line
        if raw.lstrip().startswith("-") or raw.rstrip().endswith("\\"):
            problems.append(
                "Requirements with includes, options, or continuations need manual review."
            )
        if match:
            name = match["name"].lower()
            spec = match["specifier"].strip()
            detected.append(f"{name} {spec}".strip())
            if name in found:
                problems.append(f"Multiple {name} entries need manual review.")
            found.add(name)
            new_version = None
            if name == "pydantic":
                if PYDANTIC_V1.fullmatch(spec):
                    new_version = TARGET
                else:
                    problems.append(
                        "The Pydantic requirement does not explicitly select a supported v1 range."
                    )
            else:
                pin = WHOLE_PIN.fullmatch(spec)
                if pin and Version(pin[1]) < Version("0.100"):
                    new_version = FASTAPI_TARGET
                if not pin:
                    problems.append(
                        "Use a single, explicit FastAPI version in requirements.txt for this migration path."
                    )
            if new_version:
                leading = raw[: len(raw) - len(raw.lstrip())]
                trailing = raw[len(raw.rstrip()) :]
                replacement = f"{leading}{match['name']}=={new_version}{trailing}{comment}{text}{line[len(content) :]}"
        updated.append(replacement)
    if "pydantic" not in found:
        problems.append("No direct Pydantic dependency was found in the root requirements.txt.")
    return (
        (None, detected, problems[0]) if problems else ("".join(updated).encode(), detected, None)
    )


def detect_path(members: Mapping[str, Member], requested: str) -> tuple[str | None, str | None]:
    if requested != "auto":
        if requested not in REGISTRY:
            raise RepositoryError(
                "unsupported_migration", "That migration adapter is not available yet.", 422
            )
        return requested, None
    requirements = members.get("requirements.txt")
    pydantic = bool(
        requirements and re.search(rb"(?im)^[ \t]*pydantic(?![\w.\-])", requirements.data)
    )
    react = detects_react(members)
    candidates = [
        path
        for path, detected in (
            (PYDANTIC, pydantic),
            (REACT, react),
            (DJANGO, detects_django(members)),
        )
        if detected
    ]
    if len(candidates) > 1:
        return None, "Multiple migration paths were detected. Select one migration path to review."
    return candidates[0] if candidates else PYDANTIC, None


def plan_members(
    members: Mapping[str, Member], path: str | None, reason: str | None = None
) -> Draft:
    if path == REACT:
        return plan_react(members)
    if path == DJANGO:
        return plan_django(members)
    if path is None:
        return Draft(
            {},
            sum(not entry.directory for entry in members.values()),
            sum(name.endswith(".py") and not entry.directory for name, entry in members.items()),
            0,
            [],
            [],
            reason,
        )
    return _plan_pydantic(members)


def plan_snapshot(snapshot: Snapshot, path: str = PYDANTIC) -> tuple[Draft, dict[str, Member]]:
    members = read_archive(snapshot.archive)
    return plan_members(members, path), members


def _plan_pydantic(members: Mapping[str, Member]) -> Draft:
    files = {path: member for path, member in members.items() if not member.directory}
    python_count = sum(path.endswith(".py") for path in files)
    notices = [
        "Static syntax and archive checks only. Run the project's tests before using the migration."
    ]
    if ".gitmodules" in files:
        notices.append("GitHub source archives do not include submodule checkouts.")
    if any(
        member.data.startswith(b"version https://git-lfs.github.com/spec/v1\n")
        for member in files.values()
    ):
        notices.append(
            "The snapshot contains Git LFS pointers. The underlying LFS objects are outside this archive."
        )
    manifest = files.get("requirements.txt")
    requirements, detected, reason = (
        None,
        [],
        "Add a root requirements.txt with an explicit Pydantic 1 requirement.",
    )
    if manifest is not None:
        requirements, detected, reason = _manifest(manifest.data)
    if any(path.rsplit("/", 1)[-1].lower() in LOCKS for path in files):
        reason = (
            "A dependency lockfile is present. This migration path does not regenerate lockfiles."
        )
    if any(
        path != "requirements.txt"
        and (
            name in {"pyproject.toml", "pipfile", "setup.py", "setup.cfg"}
            or name.startswith("requirements")
        )
        and b"pydantic" in member.data.lower()
        for path, member in files.items()
        if (name := path.rsplit("/", 1)[-1].lower())
    ):
        reason = "Pydantic appears in another dependency file. Review all declarations together."

    changes = {}
    edits = 0
    manual = 0
    if reason is None and requirements is not None:
        changes["requirements.txt"] = requirements
        for path, member in files.items():
            if not path.endswith(".py") or OMIT_SCAN.intersection(path.split("/")):
                continue
            if b"pydantic" not in member.data.lower():
                continue
            try:
                candidate, proposed = propose(member.data)
                if proposed:
                    ast.parse(candidate.decode("utf-8"), filename=path)
                    changes[path] = candidate
                    edits += len(proposed)
                if not proposed or re.search(
                    rb"\b(?:root_validator|validator|BaseSettings|orm_mode|parse_raw|parse_obj|pydantic\.v1|__root__)\b",
                    member.data,
                ):
                    manual += 1
            except (SyntaxError, ValueError, RecursionError):
                manual += 1
        if manual:
            label = "file" if manual == 1 else "files"
            notices.append(
                f"Review {manual} Python {label} for Pydantic patterns that the automatic rule does not cover."
            )
        if not edits:
            notices.append(
                "No automatic source edits matched. The draft updates the dependency declaration only."
            )
        if len(changes) > MAX_REVIEW_FILES:
            reason = "Too many files match this rule for one reviewed export."
    return Draft(
        {} if reason else changes, len(files), python_count, edits, detected, notices, reason
    )
