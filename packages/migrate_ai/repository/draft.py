"""A framework adapter's proposed changes and review evidence."""

import difflib
from collections.abc import Mapping
from dataclasses import dataclass

from migrate_ai.domain import sha256
from migrate_ai.repository.archive import Member

MAX_REVIEW_FILES = 100


@dataclass(frozen=True)
class Draft:
    changes: dict[str, bytes]
    file_count: int
    python_count: int
    edits: int
    detected: list[str]
    notices: list[str]
    reason: str | None

    def describe(self, members: Mapping[str, Member]) -> dict:
        return {
            "changes": [
                _preview(path, members[path].data, content)
                for path, content in sorted(self.changes.items())
            ],
            "file_count": self.file_count,
            "python_count": self.python_count,
            "edits": self.edits,
            "detected": self.detected,
            "notices": self.notices,
            "reason": self.reason,
        }


def _preview(path: str, original: bytes, updated: bytes) -> dict:
    before, after = (data.decode("utf-8").splitlines() for data in (original, updated))
    lines = list(difflib.unified_diff(before, after, f"a/{path}", f"b/{path}", lineterm=""))
    preview = "\n".join(lines)
    return {
        "path": path,
        "additions": sum(line.startswith("+") for line in lines[2:]),
        "deletions": sum(line.startswith("-") for line in lines[2:]),
        "diff": preview[:20000],
        "truncated": len(preview) > 20000,
        "sha256": sha256(updated),
    }
